"""Koşu yapılandırması — TDD-1 §18.1, TDD-2 §14.1.

Öncelik (düşükten yükseğe): kod varsayılanları < `config/default_profile.yaml` <
`config/profiles/<mode>.yaml` < `--config dosya.yaml` < `AEGIS_<BÖLÜM>__<ANAHTAR>` ortam
değişkenleri < CLI bayrakları. Birleşmiş yapılandırmadaki `${env:VAR}` başvuruları en son
çözülür; çözülen değerler sır kabul edilir (`RunConfig.secret_values()`), rapora/loglara
maskelenerek yazılır.

Platforma özgü ayarlar `platform.android`, `platform.windows` ve `platform.ios` bölümlerindedir.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from enum import StrEnum
from importlib import resources
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    field_validator,
    model_validator,
)

from aegis.core.errors import ConfigError
from aegis.core.models import NetworkMode

ENV_PREFIX = "AEGIS_"
ENV_CONFIG_DIR = "AEGIS_CONFIG_DIR"
_ENV_REF = re.compile(r"\$\{env:([A-Za-z_][A-Za-z0-9_]*)\}")

Phase = Literal["explore", "fuzz", "stress", "net_chaos"]
# Bu sözlükler katmanlar arasında iç içe birleşmez, üst katman tamamen değiştirir: kısmi değer
# (ör. yalnızca iki faz oranı) alt katmanın kalan anahtarlarıyla birleşip toplamı bozardı.
ATOMIC_PATHS: frozenset[tuple[str, ...]] = frozenset(
    {("run", "phase_ratios"), ("platform", "android", "permission_dialog_policy")}
)
EmulatorGpu = Literal["auto", "host", "swiftshader_indirect", "swangle_indirect"]
ComponentKind = Literal["activity", "service", "receiver", "provider"]
DEFAULT_PHASE_RATIOS: dict[Phase, float] = {"explore": 0.40, "fuzz": 0.35, "stress": 0.15, "net_chaos": 0.10}
ALL_COMPONENT_KINDS: tuple[ComponentKind, ...] = ("activity", "service", "receiver", "provider")


class Mode(StrEnum):
    QUICK = "quick"
    STANDARD = "standard"
    AGGRESSIVE = "aggressive"


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)


# ---------------------------------------------------------------- bölümler
class RunSection(ConfigModel):
    # Testin süresi (sn); kurulum, yetkilendirme testi ve rapor buna eklenir
    duration_s: int = Field(default=300, gt=0)
    mode: Mode = Mode.STANDARD  # süre ve faz payları için hazır profil
    master_seed: int | None = None  # verilmezse rastgele, run.json'a yazılır
    phases: Literal["auto"] | list[Phase] = "auto"  # auto: hepsi; liste verilirse yalnızca onlar
    # Fazların süredeki payı; toplamı 1 olmalı. Kapalı fazın payı ötekilere oranlarıyla dağıtılır
    phase_ratios: dict[Phase, float] = Field(default_factory=lambda: dict(DEFAULT_PHASE_RATIOS))
    # Bu sayıdan sonra yeni bulgu kaydedilmez
    max_findings: int = Field(default=200, gt=0)
    # Art arda bu kadar kurtarma denemesi sonuç vermezse koşu biter
    max_recoveries: int = Field(default=15, ge=0)
    # Her aksiyondan sonra beklenen süre
    settle_ms: int = Field(default=300, ge=0)
    # Ağ isteği, ondan en çok bu kadar önce biten aksiyona bağlanır
    correlation_window_s: float = Field(default=5.0, gt=0)
    # Koşu dizinlerinin yazıldığı yer
    output_dir: str = "reports"

    @field_validator("phase_ratios")
    @classmethod
    def _ratios_sum_to_one(cls, v: dict[Phase, float]) -> dict[Phase, float]:
        if any(r < 0 for r in v.values()):
            raise ValueError("oranlar negatif olamaz")
        if v and abs(sum(v.values()) - 1.0) > 1e-6:
            raise ValueError(f"oranların toplamı 1 olmalı (şu an {sum(v.values()):.3f})")
        return v


class GridConfig(ConfigModel):
    # Öğe ağacı vermeyen ekranlarda (oyun, canvas) dokunma ızgarasının satırları
    rows: int = Field(default=8, ge=1, le=40)
    # Aynı ızgaranın sütunları
    cols: int = Field(default=4, ge=1, le=40)


class ExploreSection(ConfigModel):
    # Keşif stratejisi: unvisited_first, weighted_novelty, random_walk ya da coordinate_grid
    strategy: str = "unvisited_first"
    # İki ekran neye göre aynı sayılır. 0: pencere adı, 1: + etkileşimli öğeler, 2: + sabit metinler,
    # 3: + işaretli ve etkin durumları, auto: 1 ile başlar, gereken ekranda 2'ye geçer
    abstraction_level: Literal["auto"] | Annotated[int, Field(ge=0, le=3)] = "auto"
    # auto iken: bir ekranın bu sayıdan fazla farklı metinli hali görülürse metinler de ayırt edici olur.
    refine_threshold: int = Field(default=4, ge=1)
    # Bir ekranda en çok bu kadar aksiyon denenir
    max_actions_per_screen: int = Field(default=40, gt=0)
    # (W9b) Aynı adlı pencerede art arda bu kadar aksiyondan sonra, başka pencerede denenmemiş aday varsa
    # oraya gidilir (yol bilinmiyorsa BACK ile pencere kapatılır). 0: kapalı
    max_actions_per_window: int = Field(default=40, ge=0)
    # Ekran içeriği bu kadar ardışık aksiyonda hiç değişmezse "donuk": BACK, sonra RESTART.
    stuck_after_actions: int = Field(default=8, ge=2)
    # Aynı parmak izli başlatma çökmesi art arda bu kadar olursa çökme döngüsü: CLEAR_DATA.
    crash_loop_threshold: int = Field(default=3, ge=1)
    dangerous_probability: float = Field(default=0.05, ge=0, le=1)  # tehlikeli öğeye dokunma olasılığı
    foreign_app_max_actions: int = Field(default=3, ge=0)  # izinli dış uygulamada en fazla aksiyon
    grid: GridConfig = Field(default_factory=GridConfig)  # coordinate_grid (ağaçsız ekranlar)
    # Metni eşleşen öğelere (çıkış, hesap silme) nadiren dokunulur
    dangerous_patterns: list[str] = Field(
        default_factory=lambda: [
            "(?i)log ?out|sign ?out|çıkış|oturumu kapat",
            "(?i)delete account|hesabı sil",
        ]
    )
    # Metni eşleşen öğelere hiç dokunulmaz
    avoid_patterns: list[str] = Field(default_factory=list)
    # Öne geçtiğinde kısa süre gezilebilen dış uygulamalar (izin penceresi, dosya seçici)
    allowed_foreign_apps: list[str] = Field(
        default_factory=lambda: [
            "com.google.android.permissioncontroller",
            "com.android.permissioncontroller",
            "com.android.documentsui",
        ]
    )
    # Keşif yeni bir form görünce hemen birkaç fuzz vakası çalıştırır
    inline_fuzz: bool = True
    # (W9b) unvisited_first önce yeni ekran açabilecek öğeleri dener ("..." ile bitenler en önde); metin
    # alanları ve onay kutuları, gezinme adayı kalmış ekran yoksa denenir
    navigation_first: bool = True

    @field_validator("dangerous_patterns", "avoid_patterns")
    @classmethod
    def _valid_regex(cls, v: list[str]) -> list[str]:
        for pattern in v:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"geçersiz düzenli ifade {pattern!r}: {exc}") from exc
        return v


# ---------------------------------------------------------------- setup flow'lar (TDD-1 §11.2)
# authz_user_b (A15): yalnızca yetkilendirme testinde, uygulama verisi silindikten sonra ikinci kullanıcının
# girişi
FlowTrigger = Literal["after_launch", "after_clear_data", "after_reinstall", "after_snapshot", "authz_user_b"]
DEFAULT_FLOW_TRIGGERS: tuple[FlowTrigger, ...] = ("after_launch",)
FlowActionName = Literal["tap", "long_press", "input_text", "clear_text", "back", "wait"]


class FlowLocator(ConfigModel):
    """Akış adımındaki öğe seçici: verilen alanların HEPSİ eşleşmeli (en az biri zorunlu)."""

    resource_id: str | None = None
    text: str | None = None
    text_contains: str | None = None
    content_desc: str | None = None
    class_name: str | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> FlowLocator:
        if not any(v is not None for v in self.model_dump().values()):
            raise ValueError("locator en az bir alan içermeli")
        return self


class FlowCondition(ConfigModel):
    """Ekran koşulu: verilenlerin hepsi doğru olmalı. `timeout_s` yalnızca `expect` için kullanılır."""

    window_name_contains: str | None = None
    element: FlowLocator | None = None
    element_gone: FlowLocator | None = None
    timeout_s: float = Field(default=10.0, ge=0)

    @model_validator(mode="after")
    def _not_empty(self) -> FlowCondition:
        if self.window_name_contains is None and self.element is None and self.element_gone is None:
            raise ValueError("koşul window_name_contains, element veya element_gone içermeli")
        return self


class FlowStep(ConfigModel):
    action: FlowActionName | None = None
    locator: FlowLocator | None = None
    value: str | None = None  # input_text metni (`${env:VAR}` önerilir)
    secret: bool = False  # değer olaylara/rapora maskelenerek yazılır
    ms: int | None = Field(default=None, ge=0)  # wait süresi
    timeout_s: float = Field(default=5.0, ge=0)  # öğenin görünmesi için en fazla bekleme
    expect: FlowCondition | None = None

    @model_validator(mode="after")
    def _shape(self) -> FlowStep:
        if (self.action is None) == (self.expect is None):
            raise ValueError("adım ya action ya da expect içermeli (ikisi birden değil)")
        needs_locator = {"tap", "long_press", "input_text", "clear_text"}
        if self.action in needs_locator and self.locator is None:
            raise ValueError(f"{self.action} için locator gerekli")
        if self.action == "input_text" and self.value is None:
            raise ValueError("input_text için value gerekli")
        if self.action == "wait" and self.ms is None:
            raise ValueError("wait için ms gerekli")
        return self


class SetupFlow(ConfigModel):
    when: list[FlowTrigger] = Field(default_factory=lambda: list(DEFAULT_FLOW_TRIGGERS), min_length=1)
    only_if: FlowCondition | None = None  # verilirse akış yalnızca koşul o an doğruysa çalışır
    steps: list[FlowStep] = Field(min_length=1)


class FuzzSection(ConfigModel):
    # Fuzz payload dosyası
    payload_file: str = "payloads/fuzz_payloads.yaml"
    # Yalnızca alan "sohbet/asistan" gibi göründüğünde seçilir (hedef tipi `chat`); "" → kapalı.
    prompt_injection_file: str = "payloads/prompt_injection.yaml"
    # Kullanılan payload kategorileri
    categories: list[str] = Field(
        default_factory=lambda: [
            "boundary",
            "encoding",
            "type_mismatch",
            "injection",
            "format_string",
            "canary",
            "prompt_injection",
        ]
    )
    # Alan başına ilk turda denenecek payload sayısı; bütün formlar bitip süre kalırsa ötekiler de denenir
    max_payloads_per_field: int = Field(default=12, gt=0)
    # (A16) Uygulamanın kodundan çıkarılan sabitlerden alan başına denenecek sayı; 0 → kapalı (ADR 0034)
    max_dictionary_per_field: int = Field(default=4, ge=0)
    # Payload yazıldıktan sonra form gönderilir
    submit_after_input: bool = True
    # (W8) Formun ilk vakasından sonra onay kutuları ve anahtarlar varsayılanın tersine çevrilip öyle
    # bırakılır: seçenek açıkken çalışan kod yolları da (başka ekranlarda da) denensin
    toggle_options: bool = True
    # explore.inline_fuzz: keşif yeni bir form ekranı görünce o ekranda (ve aynı adlı pencerede toplam) hemen
    # çalıştırılan vaka sayısı
    inline_cases_per_screen: int = Field(default=2, ge=0)
    # Gönderimde diğer alanlara yazılan geçerli değerler; `{canary}` yeni canary ile değişir.
    valid_values: dict[str, str] = Field(
        default_factory=lambda: {
            "email": "aegis+{canary}@example.com",
            "password": "{canary}",
            "phone": "+905551112233",
            "number": "42",
            "search": "aegis",
            "url": "https://example.com/aegis",
            "chat": "Merhaba",
            "free_text": "Aegis {canary}",
        }
    )


class PrivacySection(ConfigModel):
    """Canary tabanlı gizlilik oracle'ları (TDD-1 §8.4, ADR 0010)."""

    # Uygulama depolaması (yetenek varsa) bu aralıkla, parola canary'li gönderimden sonra ve koşu
    # sonunda taranır.
    storage_scan_interval_s: float = Field(default=120.0, gt=0)
    storage_scan_after_submit_s: float = Field(default=5.0, ge=0)
    # Setup flow'daki `secret: true` değerler de canary gibi izlenir (log/depolama sızıntısı).
    watch_setup_secrets: bool = True
    min_secret_length: int = Field(default=6, ge=4)  # daha kısa sırlar her yerde eşleşir


class RapidTapConfig(ConfigModel):
    # Art arda dokunma sayısı
    count: int = Field(default=20, gt=0)
    # Dokunuşlar arasındaki süre
    interval_ms: int = Field(default=50, gt=0)


class RapidBackConfig(ConfigModel):
    # Art arda geri tuşu sayısı
    count: int = Field(default=5, gt=0)
    # Basışlar arasındaki süre
    interval_ms: int = Field(default=100, gt=0)


class StressSection(ConfigModel):
    """Stres senaryoları (TDD-1 §9, TDD-2 §10; ADR 0021). `*_probability` değerleri senaryo seçim
    ağırlığıdır; kalan pay (1 − toplam) rapid tap'e gider. Yeteneği olmayan senaryo seçilmez."""

    rapid_tap: RapidTapConfig = Field(default_factory=RapidTapConfig)
    rotate_probability: float = Field(default=0.15, ge=0, le=1)  # işlem sırasında döndürme
    rotate_after_tap_ms: tuple[int, int] = (100, 500)  # gönderim dokunuşundan sonra döndürme gecikmesi
    # Uygulamayı arka plana alıp geri getirme
    background_probability: float = Field(default=0.10, ge=0, le=1)
    # Arka planda kalma süresi
    background_duration_ms: tuple[int, int] = (200, 5000)
    rapid_back: RapidBackConfig = Field(default_factory=RapidBackConfig)
    # Art arda geri tuşu
    rapid_back_probability: float = Field(default=0.05, ge=0, le=1)
    # Bellek baskısı bildirimi gönderme
    memory_pressure_probability: float = Field(default=0.05, ge=0, le=1)
    # Gönderilen bellek baskısı seviyeleri
    trim_memory_levels: tuple[str, ...] = ("RUNNING_CRITICAL", "RUNNING_LOW")
    process_death_probability: float = Field(default=0.10, ge=0, le=1)  # HOME → kill → son görev
    # Süreç öldürülmeden önce arka planda geçen süre
    process_death_background_ms: int = Field(default=1000, ge=0)
    # Sistem temasını ya da yazı boyutunu değiştirip geri alma (ADR 0093). Toplam 1'i aşarsa ağırlıklar
    # orantılı küçülür.
    setting_change_probability: float = Field(default=0.05, ge=0, le=1)
    # (W8, ADR 0046) Windows senaryoları. Yalnızca sürücünün yeteneği varsa ağırlığa girer; Android'de seçim
    # dağılımı değişmez.
    # Pencereyi uç boyutlara getirme (en küçük, en büyük, ekrandan büyük)
    resize_probability: float = Field(default=0.05, ge=0, le=1)
    # Pencereye DPI değişimi bildirme
    dpi_change_probability: float = Field(default=0.03, ge=0, le=1)
    # Açık/koyu tema değişimi (geri alınır)
    theme_change_probability: float = Field(default=0.03, ge=0, le=1)
    # Uygulamanın ikinci örneğini başlatma
    second_instance_probability: float = Field(default=0.03, ge=0, le=1)
    # Odaktaki alana panodan uzun ya da bozuk metin yapıştırma
    paste_probability: float = Field(default=0.05, ge=0, le=1)

    @field_validator("background_duration_ms", "rotate_after_tap_ms")
    @classmethod
    def _ordered(cls, v: tuple[int, int]) -> tuple[int, int]:
        if not 0 <= v[0] <= v[1]:
            raise ValueError("[en az, en çok] ve 0 <= en az <= en çok olmalı")
        return v

    @model_validator(mode="after")
    def _weights(self) -> StressSection:
        total = (
            self.rotate_probability
            + self.background_probability
            + self.rapid_back_probability
            + self.memory_pressure_probability
            + self.process_death_probability
        )
        if total > 1 + 1e-9:
            raise ValueError(f"stres olasılıklarının toplamı 1'i aşamaz ({total:.2f})")
        # Windows senaryoları ayrı denetlenir: yalnızca yetenek varsa ağırlığa girerler; toplamla 1'i
        # aşarlarsa stres motoru ağırlıkları orantılı küçültür (ADR 0046).
        windows = (
            self.resize_probability
            + self.dpi_change_probability
            + self.theme_change_probability
            + self.second_instance_probability
            + self.paste_probability
        )
        if windows > 1 + 1e-9:
            raise ValueError(f"Windows stres olasılıklarının toplamı 1'i aşamaz ({windows:.2f})")
        return self


class MemoryTrendConfig(ConfigModel):
    # Bellek artışı için en az ölçüm sayısı
    min_samples: int = Field(default=12, ge=2)
    # Bundan hızlı artış (KB/dk) bulgu olur
    slope_kb_per_min: float = Field(default=2048, gt=0)
    # Artışın doğrusallığı en az bu kadar olmalı
    r2: float = Field(default=0.8, ge=0, le=1)


class TelemetrySection(ConfigModel):
    # Kaç aksiyonda bir bellek ve işlemci ölçülür
    sample_every_n_actions: int = Field(default=5, gt=0)
    memory_trend: MemoryTrendConfig = Field(default_factory=MemoryTrendConfig)


class EvidenceSection(ConfigModel):
    """Kanıt deposu (TDD-1 §16.1, ADR 0022)."""

    # Bulgulara kanıt (ekran görüntüsü, log, stack trace) eklenir
    enabled: bool = True
    # İlk kez görülen ekranın görüntüsü alınır
    screenshot_on_new_screen: bool = True
    screenshot_every_n_actions: int = Field(default=10, ge=0)  # halka tampon için; 0 = kapalı
    ring_size: int = Field(default=10, ge=0)  # kalıcı olmayan son ekran görüntüleri
    pin_preceding: int = Field(default=3, ge=0)  # bulguda kalıcılaştırılan önceki ekran görüntüleri
    # Kanıt dizininin sınırı; aşılınca en eski kalıcı olmayan dosyalar silinir
    max_mb: float = Field(default=500, gt=0)
    log_buffer_s: int = Field(default=300, gt=0)  # log penceresi için tutulan geçmiş
    # Bulguya eklenen log satırı sınırı
    max_log_window_lines: int = Field(default=2000, gt=0)


class ChaosConfig(ConfigModel):
    # Sunucu yanıtları bilerek bozulur (`--enable-proxy-chaos`)
    enabled: bool = False
    # Bozma kuralları
    rules_file: str = "payloads/chaos_rules.yaml"
    window_s: float = Field(default=8.0, gt=0)  # bozuk yanıttan sonra bu sürede olan çökme ona bağlanır
    loading_timeout_s: float = Field(default=15.0, gt=0)  # yüklenme göstergesi bu kadar durursa bulgu
    reopen_app: bool = True  # kaos fazında uygulama yeniden açılır: açılış istekleri de denensin
    # Kısa koşuda fazın oranı yetmezse faz buna uzatılır; koşunun en çok beşte biri (run.phases: auto iken)
    min_duration_s: float = Field(default=60.0, ge=0)


MockMatch = Literal["body", "query", "path", "template"]
MockMissing = Literal["passthrough", "404", "502"]


class OfflineMockConfig(ConfigModel):
    """(A14) Yanıtları önceki bir koşunun kaydından verir; sunucu gerekmez (ADR 0033)."""

    file: str | None = None  # bir koşunun network/flows.mitm dosyası
    # Birebir aynı istek kayıtta yoksa eşleşme en çok bu kadar gevşetilir (template: /notes/{id})
    match: MockMatch = "template"
    on_missing: MockMissing = "502"  # kayıtta olmayan istek


class NetworkSection(ConfigModel):
    # HTTP(S) trafiği yakalanır (`--enable-proxy`)
    enabled: bool = False
    # system_proxy: cihazın proxy ayarı; wireguard: onu yok sayan uygulamalar için tünel
    # (`aegis net wireguard`); local_capture Android'de yok
    mode: NetworkMode = NetworkMode.SYSTEM_PROXY
    port: int = Field(default=8080, ge=1, le=65535)  # doluysa otomatik boş port
    # `mode: wireguard` (UDP). Cihazdaki tünel yapılandırmasında yazılıdır; doluysa başka porta geçilmez.
    wireguard_port: int = Field(default=51820, ge=1, le=65535)
    # system_store_root: root'lu emülatörde CA yalnızca hedef uygulamaya sistem CA'sı gibi görünür (ADR 0031)
    ca_strategy: Literal["auto", "debug_overrides", "system_store_root", "none"] = "auto"
    # HTTPS'in yakalanabildiğine karar vermek için beklenen süre
    verify_window_s: float = Field(default=30.0, gt=0)
    # Sunucu sertifikasını doğrulama: yalnızca kendi imzalı geliştirme sunucuları için.
    upstream_insecure: bool = False
    # İnternete yalnız okuma istekleri (GET/HEAD/OPTIONS) çıkar; yalnızca proxy'den geçen trafikte
    read_only: bool = False
    chaos: ChaosConfig = Field(default_factory=ChaosConfig)
    record_offline_mock: bool = True  # ham kayıt (network/flows.mitm): sunucusuz yeniden oynatma için
    # (A16) Ham kayıt bu boyutu aşacakken yeni dosyaya geçilir; en çok 2 eski parça saklanır (toplam 3 katı)
    raw_log_max_mb: int = Field(default=200, gt=0)
    offline_mock: OfflineMockConfig = Field(default_factory=OfflineMockConfig)


class AuthzSection(ConfigModel):
    """(A15) İki kullanıcı arasında yetki testi; gerçek sunucuya istek gönderir (ADR 0008)."""

    enabled: bool = False  # scope.yaml olmadan açılamaz
    # İzin verilen hostlar ve yetki beyanı
    scope_file: str = "config/scope.yaml"
    similarity_threshold: float = Field(default=0.9, gt=0, le=1)  # A'nın yanıtına benzerlik
    max_examples: int = Field(default=3, ge=1)  # bir uç noktada denenen en çok kayıt
    timeout_s: float = Field(default=10.0, gt=0)  # istek başına
    login_wait_s: float = Field(default=10.0, ge=0)  # B girişinden sonra kimliğinin görülmesi için


class LlmSection(ConfigModel):
    # Bu sürümde LLM kullanan bir özellik yok; bölüm ileriki sürümler için ayrılmıştır
    enabled: bool = False
    # Yalnızca bu bilgisayardaki sunucu kabul edilir
    base_url: str = "http://127.0.0.1:11434"
    # Model adı
    model: str = ""
    # İstek zaman aşımı
    timeout_s: float = Field(default=30.0, gt=0)

    @field_validator("base_url")
    @classmethod
    def _loopback_only(cls, v: str) -> str:
        host = (urlsplit(v).hostname or "").lower()
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise ValueError(
                f"LLM yalnızca loopback adresine bağlanabilir (127.0.0.1, ::1, localhost); verilen: {v!r}"
            )
        return v


class RedactionSection(ConfigModel):
    # `secret` adlı grup varsa yalnızca o kısım maskelenir; yoksa eşleşmenin tamamı.
    patterns: list[str] = Field(
        default_factory=lambda: [
            r"(?i)bearer\s+(?P<secret>[a-z0-9._~+/=-]+)",
            r'(?i)"(?:password|passwd|pwd|secret|token|access_token|refresh_token|id_token)"\s*:\s*"(?P<secret>[^"]*)"',
        ]
    )

    @field_validator("patterns")
    @classmethod
    def _valid_regex(cls, v: list[str]) -> list[str]:
        for pattern in v:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"geçersiz düzenli ifade {pattern!r}: {exc}") from exc
        return v


class StaticSection(ConfigModel):
    enabled: bool = True  # (A11) Android koşularında STATIC fazı (`aegis run --no-static` kapatır)
    depth: Literal["manifest", "full"] = "manifest"
    # `depth: full` analizinin süre sınırı
    timeout_s: float = Field(default=300.0, gt=0)
    required_target_sdk: int = Field(default=36, gt=0)  # STATIC-AND-011 (Play zorunlu seviyesi, 2026-12)
    # STATIC-IOS-016 (App Store'un kabul ettiği en eski iOS SDK'sı, 2026-12)
    required_ios_sdk: int = Field(default=26, gt=0)
    # STATIC-IOS-017 (App Store'un kabul ettiği en düşük hedef iOS sürümü, 2026-12)
    required_ios_min: int = Field(default=13, gt=0)
    # Kod kurallarında atlanan kitaplık paketleri
    ignore_packages: list[str] = Field(
        default_factory=lambda: [
            "androidx.",
            "android.support.",
            "com.google.",
            "kotlin.",
            "kotlinx.",
            "okhttp3.",
            "okio.",
            "retrofit2.",
            "com.squareup.",
            # A17: kripto/yardımcı kütüphanelerin kendi şifre kipi ve EST istemcisi uygulamanın kararı değil
            "org.bouncycastle.",
            "org.spongycastle.",
            "org.apache.commons.",
            # Her adı kabul eden doğrulayıcı sınıf kütüphanede hep vardır; bulgu onu kullanmaktır (ADR 0102)
            "org.apache.http.",
        ]
    )


# ---------------------------------------------------------------- platform.android (TDD-2 §14.1)
class PermissionDialogPolicy(ConfigModel):
    # İzin penceresinde izin verme olasılığı
    allow: float = Field(default=0.8, ge=0, le=1)
    # Reddetme olasılığı; `allow` ile toplamı 1 olmalı
    deny: float = Field(default=0.2, ge=0, le=1)

    @model_validator(mode="after")
    def _sum_to_one(self) -> PermissionDialogPolicy:
        if abs(self.allow + self.deny - 1.0) > 1e-6:
            raise ValueError("allow + deny = 1 olmalı")
        return self


class AndroidUiConfig(ConfigModel):
    # Ekran okumanın zaman aşımı
    dump_timeout_s: float = Field(default=10.0, gt=0)
    # uiautomator2 yanıt vermezse `uiautomator dump` denenir
    fallback_uiautomator_cli: bool = True
    # Öğeleri okunabilen dış uygulamalar
    allowed_foreign_apps: list[str] = Field(
        default_factory=lambda: [
            "com.google.android.permissioncontroller",
            "com.android.permissioncontroller",
            "com.android.documentsui",
        ]
    )


class AndroidInputConfig(ConfigModel):
    # Uzun metin bu boyda parçalarla yazılır
    long_text_chunk: int = Field(default=1000, gt=0)
    # Metin yazıldıktan sonra klavye kapatılır
    hide_keyboard_after_input: bool = True


class AndroidTelemetryConfig(ConfigModel):
    fd_metrics: bool | Literal["auto"] = "auto"  # auto → debuggable ise açık
    # meminfo'dan önce `run-as <paket> kill -10 <pid>` (ART: SIGUSR1 → GC); ADR 0023. Toplanmamış
    # Activity'ler "Activities" sayısını oynatır; GC sonrası sayı yalnızca tutulanları gösterir.
    gc_before_meminfo: bool | Literal["auto"] = "auto"  # auto → debuggable ya da root'lu emülatör
    # Çöp toplamadan sonra ölçüme kadar beklenen süre
    gc_settle_ms: int = Field(default=100, ge=0)
    # Kapatılmış ekran bellekte kalıyorsa onu tutan nesne bellek dökümünden bulunur (koşu başına en çok 6 kez)
    activity_holders: bool = True


class AndroidStorageConfig(ConfigModel):
    scan: bool | Literal["auto"] = "auto"  # auto → debuggable ise açık (run-as)
    max_file_kb: int = Field(default=1024, gt=0)  # prefs/files: daha büyük dosya atlanır
    max_db_kb: int = Field(default=51200, gt=0)  # databases/*.db


class AndroidComponentsConfig(ConfigModel):
    # Dışa açık bileşenler ve deep link'ler bozuk girdilerle denenir
    enabled: bool = True
    budget_ratio: float = Field(default=0.10, ge=0, le=1)
    include: list[ComponentKind] = Field(  # denenecek bileşen türleri
        default_factory=lambda: list(ALL_COMPONENT_KINDS)
    )
    # Deep link'ler de denenir
    deep_links: bool = True
    extras_file: str = "payloads/intent_extras.yaml"  # genel anahtarlar + tip mutasyonları (ADR 0026)
    settle_ms: int = Field(default=1500, ge=0)  # her başlatmadan sonra bekleme (TDD-2 §9.1)
    max_same_crash: int = Field(default=3, gt=0)  # bileşen aynı çökmeyi bu kadar verirse kalanı atlanır


class AndroidStressConfig(ConfigModel):
    process_death_restore: bool = True  # arka planda süreci öldürüp son görevden geri yükleme
    # Süreç öldürülünce bozulan ya da kaybolan kayıt dosyası aranır (debuggable ya da root'lu emülatör)
    check_saves: bool = True


class AndroidSection(ConfigModel):
    device_serial: str | None = None  # birden çok cihaz varsa zorunlu
    avd_name: str | None = None  # verilirse ve cihaz yoksa emülatör başlatılır (ör. aegis34)
    # Aracın başlattığı emülatör penceresiz açılır
    headless: bool = False
    # Aracın başlattığı emülatörün çizim yolu (`-gpu`). Verilmezse penceresizde swiftshader_indirect,
    # pencerelide emülatörün kendi seçimi. Uygulama emülatörü kapatıyorsa swangle_indirect deneyin (ADR 0087)
    emulator_gpu: EmulatorGpu | None = None
    # Emülatörün açılması için en uzun bekleme
    boot_timeout_s: float = Field(default=180.0, gt=0)
    # Kurtarmada emülatör anlık görüntüsüne dönülür. Her biri ~4 GB disk kullanır; Windows'ta (WHPX) yükleme
    # emülatörü çökertebildiği için kapalıdır (ADR 0020)
    use_snapshot: bool = False
    # Koşu süresince sistem animasyonları kapatılır; sonunda geri açılır
    disable_animations: bool = True
    grant_runtime_permissions: bool = True  # çalışma zamanı izinleri kurulumda verilir
    # İmzası farklı kurulu uygulama kaldırılabilir; verisi silinir
    allow_uninstall_existing: bool = False
    permission_dialog_policy: PermissionDialogPolicy = Field(default_factory=PermissionDialogPolicy)
    ui: AndroidUiConfig = Field(default_factory=AndroidUiConfig)
    input: AndroidInputConfig = Field(default_factory=AndroidInputConfig)
    telemetry: AndroidTelemetryConfig = Field(default_factory=AndroidTelemetryConfig)
    storage: AndroidStorageConfig = Field(default_factory=AndroidStorageConfig)
    components: AndroidComponentsConfig = Field(default_factory=AndroidComponentsConfig)
    stress: AndroidStressConfig = Field(default_factory=AndroidStressConfig)


class WindowsUiConfig(ConfigModel):
    # UI Automation ağacında en çok derinlik
    max_depth: int = Field(default=30, ge=1)
    # Bir ekranda okunacak en çok öğe
    max_elements: int = Field(default=2000, ge=1)
    # Bir ağaç okumasının üst süresi
    read_timeout_ms: int = Field(default=3000, ge=100)


DEFAULT_ARGV_DENY = (
    "register",
    "unregister",
    "regserver",
    "unregserver",
    "install",
    "uninstall",
    "uninst",
    "remove",
    "delete",
    "purge",
    "wipe",
    "erase",
    "format",
    "reset",
    "factory",
    "clean",
    "logout",
    "signout",
    "update",
    "upgrade",
    "setup",
    "elevate",
    "runas",
    "service",
    "embedding",
    "shutdown",
    "reboot",
    "restart",
    "kill",
)


class WindowsSurfaceConfig(ConfigModel):
    """(W8, ADR 0046) Windows saldırı yüzeyi fazı: komut satırı argümanları, protokol adresleri ve dosya
    ilişkilendirmeleri bozuk girdilerle denenir. Her vaka uygulamayı o girdiyle yeniden başlatır."""

    # Faz etkin
    enabled: bool = True
    # Koşu süresinin bu faza ayrılan payı
    budget_ratio: float = Field(default=0.10, ge=0, le=1)
    # Komut satırı argüman fuzz'ı
    argv: bool = True
    # Protokol (URI) işleyicisi fuzz'ı
    uris: bool = True
    # Dosya ilişkilendirmesi fuzz'ı (bozuk örnek dosyalar)
    files: bool = True
    # Statik ve kayıt defteri bulgularına ek denenecek şemalar ("aegisnotes")
    schemes: list[str] = Field(default_factory=list)
    # Ek denenecek dosya uzantıları (".aegisnote")
    file_types: list[str] = Field(default_factory=list)
    # Ek denenecek bayraklar ("--safe-mode")
    flags: list[str] = Field(default_factory=list)
    # Bu sözcükleri içeren bayraklar denenmez (sistemi ya da kullanıcı verisini değiştirebilir)
    argv_deny: list[str] = Field(default_factory=lambda: list(DEFAULT_ARGV_DENY))
    # Bir başlatmadaki argümanların toplam uzunluğu (Windows komut satırı sınırı 32767)
    max_arg_chars: int = Field(default=8000, ge=64, le=30000)
    # Üretilen bozuk dosyanın en büyük boyutu
    max_file_bytes: int = Field(default=1_048_576, ge=1024, le=16_777_216)
    # Her başlatmadan sonra bekleme
    settle_ms: int = Field(default=2000, ge=0)
    # Aynı grup aynı çökmeyi bu kadar verirse kalanı atlanır
    max_same_crash: int = Field(default=3, gt=0)


class WindowsStressConfig(ConfigModel):
    """(W8, ADR 0046) Windows stres komutlarının ayarları; seçim ağırlıkları `stress` bölümündedir."""

    # Bellek baskısı (iş nesnesi sınırı): trim düzeyi → anlık bellek kullanımının üstüne bırakılan pay
    memory_headroom_mb: dict[str, int] = Field(
        default_factory=lambda: {"RUNNING_CRITICAL": 16, "RUNNING_LOW": 64, "COMPLETE": 4}
    )
    # Bellek sınırının uygulandığı süre; sonra kaldırılır
    memory_limit_hold_ms: int = Field(default=3000, ge=0)
    # Denenecek DPI değerleri
    dpi_values: list[int] = Field(default_factory=lambda: [144, 192, 96])
    # İkinci örneğin gözlendiği süre
    second_instance_wait_ms: int = Field(default=3000, ge=0)
    # Yapıştırılan metnin en çok uzunluğu
    paste_max_chars: int = Field(default=100_000, ge=1)


class WindowsSection(ConfigModel):
    # Uygulamanın çalışacağı yalıtım düzeyi
    isolation: Literal["none", "sandbox", "hyperv", "remote"] = "none"
    # UI Automation sınırları
    ui: WindowsUiConfig = Field(default_factory=WindowsUiConfig)
    # Geri gitme davranışı
    back_strategy: Literal["escape_then_close", "escape", "close"] = "escape_then_close"
    # Onay düğmelerinde tanınan adlar
    confirm_button_names: list[str] = Field(
        default_factory=lambda: ["OK", "Tamam", "Yes", "Evet", "Save", "Kaydet", "Open", "Aç"]
    )
    # İptal düğmelerinde tanınan adlar
    cancel_button_names: list[str] = Field(
        default_factory=lambda: ["Cancel", "İptal", "No", "Hayır", "Close", "Kapat"]
    )
    # Uygulama verisi yolları; {app} uygulama adıyla değiştirilir
    app_data_paths: list[str] = Field(default_factory=lambda: [r"%APPDATA%\{app}", r"%LOCALAPPDATA%\{app}"])
    # Gizlilik taramasında taranacak veri dizinleri; {app} uygulama adıyla değiştirilir
    privacy_scan_paths: list[str] = Field(
        default_factory=lambda: [
            r"%APPDATA%\{app}",
            r"%LOCALAPPDATA%\{app}",
            r"%USERPROFILE%\AppData\LocalLow\{app}",
            r"%PROGRAMDATA%\{app}",
        ]
    )
    # HKCU altında taranacak kayıt defteri anahtarları; {app} uygulama adıyla değiştirilir
    privacy_registry_keys: list[str] = Field(default_factory=lambda: [r"Software\{app}"])
    # Uygulamayı başlatma yöntemi
    launch: Literal["exe", "aumid", "shell"] = "exe"
    # (W9, ADR 0047) Chromium tabanlı arayüzlerde (Electron, CEF, WebView2) web içeriği ağacını açma:
    # auto → ağaç boşsa bir kez --force-renderer-accessibility ile yeniden başlatır; always → her başlatmada
    chromium_accessibility: Literal["auto", "always", "never"] = "auto"
    # (W9b) Swing/AWT pencerelerini Java Access Bridge ile okuma. auto → Swing penceresinde UIA ağacı boşsa ve
    # uygulamanın Java çalışma zamanında jdk.accessibility modülü ile köprü DLL'leri varsa, uygulama bir kez
    # köprü açık olarak yeniden başlatılır (yalnız süreç ortamı; kullanıcı ayarı değişmez).
    # never → kapalı
    java_access_bridge: Literal["auto", "never"] = "auto"
    # (W8) Saldırı yüzeyi fazı
    surface: WindowsSurfaceConfig = Field(default_factory=WindowsSurfaceConfig)
    # (W8) Windows stres komutları
    stress: WindowsStressConfig = Field(default_factory=WindowsStressConfig)


class IosSection(ConfigModel):
    """(19b, ADR 0052) iOS simülatörü; yalnızca macOS + Xcode."""

    # Kullanılacak simülatörün UDID'si. Boşsa koşu için yeni bir simülatör oluşturulur ve sonunda silinir
    simulator: str = ""
    # Oluşturulacak simülatörün cihaz türü ("iPhone 17"); boşsa en yeni iOS'un ilk iPhone'u
    device_type: str = ""
    # Simülatörün açılması için en uzun bekleme
    boot_timeout_s: float = Field(default=420.0, gt=0)
    # Hazır WebDriverAgent klasörü; boşsa ~/.aegis/wda içinde aranır
    wda_path: str = ""
    # WebDriverAgent'ın yanıt vermeye başlaması için en uzun bekleme
    wda_timeout_s: float = Field(default=420.0, gt=0)
    # Ekran ağacı okumasının üst süresi
    tree_timeout_s: float = Field(default=30.0, gt=0)
    # Konum, fotoğraf, rehber gibi izinler uygulama açılmadan verilir
    grant_permissions: bool = True
    # Bir alana yazılacak en uzun metin; daha uzunu denenmez (harfler tek tek yazılır)
    max_text_chars: int = Field(default=2000, ge=1)
    # Çökme raporunun yazılması için en uzun bekleme (sistem raporu 8–90 sn sonra yazar)
    crash_report_wait_s: float = Field(default=90.0, ge=0)
    # Uygulamanın veri klasörü gizlilik için taranır
    storage_scan: bool = True
    # Taranan bir dosyanın en büyük boyutu
    max_file_kb: int = Field(default=1024, ge=1)
    # Taranan bir veritabanının en büyük boyutu
    max_db_kb: int = Field(default=51200, ge=1)


class PlatformSection(ConfigModel):
    android: AndroidSection = Field(default_factory=AndroidSection)
    windows: WindowsSection = Field(default_factory=WindowsSection)
    ios: IosSection = Field(default_factory=IosSection)


# ---------------------------------------------------------------- kök
class ReportSection(ConfigModel):
    suppressions_file: str = ""  # (A16) bilinen bulgular; boş → yok (ADR 0035)


class RunConfig(ConfigModel):
    schema_version: Literal[1] = 1
    run: RunSection = Field(default_factory=RunSection)
    explore: ExploreSection = Field(default_factory=ExploreSection)
    fuzz: FuzzSection = Field(default_factory=FuzzSection)
    privacy: PrivacySection = Field(default_factory=PrivacySection)
    stress: StressSection = Field(default_factory=StressSection)
    telemetry: TelemetrySection = Field(default_factory=TelemetrySection)
    evidence: EvidenceSection = Field(default_factory=EvidenceSection)
    network: NetworkSection = Field(default_factory=NetworkSection)
    authz: AuthzSection = Field(default_factory=AuthzSection)
    llm: LlmSection = Field(default_factory=LlmSection)
    redaction: RedactionSection = Field(default_factory=RedactionSection)
    static: StaticSection = Field(default_factory=StaticSection)
    report: ReportSection = Field(default_factory=ReportSection)
    platform: PlatformSection = Field(default_factory=PlatformSection)
    setup_flows: dict[str, SetupFlow] = Field(default_factory=dict)

    _secret_values: tuple[str, ...] = PrivateAttr(default=())

    def secret_values(self) -> tuple[str, ...]:
        """`${env:VAR}` ile çözülen değerler — Redactor'a sır olarak verilir."""
        return self._secret_values


# ---------------------------------------------------------------- yükleme
def default_config_dir() -> Path:
    """Varsayılan yapılandırma dizini: `AEGIS_CONFIG_DIR` > pakete gömülü kopya > depo kökü `config/`."""
    override = os.environ.get(ENV_CONFIG_DIR)
    if override:
        return Path(override)
    packaged = Path(str(resources.files("aegis"))) / "_data" / "config"
    if (packaged / "default_profile.yaml").is_file():
        return packaged
    return Path(__file__).resolve().parents[3] / "config"


def load_config(
    cli_overrides: Mapping[str, Any] | None = None,
    config_file: Path | None = None,
    mode: str | None = None,
    *,
    env: Mapping[str, str] | None = None,
    config_dir: Path | None = None,
) -> RunConfig:
    """Katmanları birleştirip doğrulanmış `RunConfig` döndürür; hata → `ConfigError` (alan yoluyla)."""
    env = os.environ if env is None else env
    cfg_dir = config_dir or default_config_dir()

    base = _read_yaml(cfg_dir / "default_profile.yaml", required=True)
    file_layer = _read_yaml(config_file, required=True) if config_file else {}
    env_layer = _env_layer(env)
    cli_layer = _expand_dotted(cli_overrides or {})

    chosen = mode or next(
        (
            str(m)
            for layer in (cli_layer, env_layer, file_layer, base)
            if (m := _get(layer, ("run", "mode"))) is not None
        ),
        Mode.STANDARD.value,
    )
    valid_modes = [m.value for m in Mode]
    if chosen not in valid_modes:
        raise ConfigError(f"run.mode: geçersiz mod {chosen!r}; geçerli değerler: {', '.join(valid_modes)}")
    profile = _read_yaml(cfg_dir / "profiles" / f"{chosen}.yaml", required=True)

    merged = _deep_merge(base, profile, file_layer, env_layer, cli_layer)
    for section, value in merged.items():
        if value is not None and not isinstance(value, dict) and section in RunConfig.model_fields:
            field = RunConfig.model_fields[section]
            if isinstance(field.annotation, type) and issubclass(field.annotation, BaseModel):
                raise ConfigError(f"{section}: bir bölüm (eşleme) olmalı; girilen: {value!r}")
    merged.setdefault("run", {})["mode"] = chosen
    resolved, secrets = _resolve_env_refs(merged, env, ())

    try:
        config = RunConfig.model_validate(resolved)
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(exc)) from exc
    config._secret_values = tuple(sorted(set(secrets)))
    return config


def config_sha256(config: RunConfig) -> str:
    """Birleşmiş yapılandırmanın kanonik JSON'unun sha256'sı (run_started olayına yazılır).

    Koşunun DAVRANIŞINI etkilemeyen alanlar (`run.output_dir`) özete girmez: aynı yapılandırma
    farklı bir rapor dizinine yazıldığında da aynı özeti (ve aynı events.jsonl'ı) verir.
    """
    data = config.model_dump(mode="json")
    data["run"].pop("output_dir", None)
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


# ---------------------------------------------------------------- yardımcılar
def _read_yaml(path: Path | None, *, required: bool) -> dict[str, Any]:
    if path is None:
        return {}
    if not path.is_file():
        if required:
            raise ConfigError(f"yapılandırma dosyası bulunamadı: {path}")
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: YAML ayrıştırılamadı: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: kök bir eşleme (mapping) olmalı")
    return data


def _env_layer(env: Mapping[str, str]) -> dict[str, Any]:
    """`AEGIS_RUN__DURATION_S=600` → `{"run": {"duration_s": "600"}}` (tür dönüşümü Pydantic'te).

    Yalnızca `[...]` / `{...}` YAML olarak ayrıştırılır; `null` / `~` boş değerdir; kalan her şey
    metin kalır. Böylece YAML 1.1 tuzakları (`no` → False, `0123` → 83) cihaz seri numarası veya
    model adı gibi metin alanlarını bozmaz.
    """
    layer: dict[str, Any] = {}
    for name, raw in env.items():
        if not name.startswith(ENV_PREFIX) or "__" not in name:
            continue
        keys = tuple(part.lower() for part in name[len(ENV_PREFIX) :].split("__"))
        if any(not k for k in keys):
            raise ConfigError(f"geçersiz ortam değişkeni adı: {name}")
        _set(layer, keys, _parse_env_value(name, raw))
    return layer


def _parse_env_value(name: str, raw: str) -> Any:
    text = raw.strip()
    if text.lower() in {"null", "~"}:
        return None
    if text.startswith(("[", "{")):
        try:
            return yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise ConfigError(f"{name}: değer ayrıştırılamadı: {exc}") from exc
    return raw


def _expand_dotted(overrides: Mapping[str, Any]) -> dict[str, Any]:
    """`{"run.duration_s": 60}` ve iç içe sözlükleri aynı biçime getirir."""
    out: dict[str, Any] = {}
    for key, value in overrides.items():
        if value is None:
            continue  # verilmemiş CLI bayrağı
        expanded = _expand_dotted(value) if isinstance(value, Mapping) else value
        _set(out, tuple(key.split(".")), expanded)
    return out


def _get(data: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    node: Any = data
    for key in keys:
        if not isinstance(node, Mapping) or key not in node:
            return None
        node = node[key]
    return node


def _set(data: dict[str, Any], keys: tuple[str, ...], value: Any) -> None:
    node = data
    for key in keys[:-1]:
        child = node.get(key)
        if not isinstance(child, dict):
            child = {}
            node[key] = child
        node = child
    last = keys[-1]
    if isinstance(value, dict) and isinstance(node.get(last), dict):
        node[last] = _deep_merge(node[last], value)
    else:
        node[last] = value


def _deep_merge(*layers: Mapping[str, Any], path: tuple[str, ...] = ()) -> dict[str, Any]:
    """Sözlükler iç içe birleşir; listeler, skalerler ve `ATOMIC_PATHS` üst katmanla tamamen değişir."""
    result: dict[str, Any] = {}
    for layer in layers:
        for key, value in layer.items():
            child = (*path, str(key))
            if isinstance(value, Mapping) and isinstance(result.get(key), dict) and child not in ATOMIC_PATHS:
                result[key] = _deep_merge(result[key], value, path=child)
            elif isinstance(value, Mapping):
                result[key] = _deep_merge(value, path=child)
            else:
                result[key] = value
    return result


def resolve_env_refs(node: Any, env: Mapping[str, str], path: tuple[str, ...]) -> tuple[Any, list[str]]:
    """`${env:VAR}` başvurularını çözer; (çözülmüş değer, çözülen sırlar)."""
    return _resolve_env_refs(node, env, path)


def _resolve_env_refs(node: Any, env: Mapping[str, str], path: tuple[str, ...]) -> tuple[Any, list[str]]:
    if isinstance(node, str):
        secrets: list[str] = []

        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in env:
                where = ".".join(path) or "<kök>"
                raise ConfigError(f"{where}: ortam değişkeni tanımlı değil: {name} (${{env:{name}}})")
            secrets.append(env[name])
            return env[name]

        return _ENV_REF.sub(replace, node), secrets
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        collected: list[str] = []
        for key, value in node.items():
            out[key], found = _resolve_env_refs(value, env, (*path, str(key)))
            collected.extend(found)
        return out, collected
    if isinstance(node, list):
        items: list[Any] = []
        collected = []
        for index, value in enumerate(node):
            item, found = _resolve_env_refs(value, env, (*path, str(index)))
            items.append(item)
            collected.extend(found)
        return items, collected
    return node, []


def _format_validation_error(exc: ValidationError) -> str:
    lines = ["geçersiz yapılandırma:"]
    for err in exc.errors():
        loc = ".".join(str(part) for part in err["loc"]) or "<kök>"
        given = err.get("input")
        suffix = "" if isinstance(given, (dict, list)) else f" (girilen: {given!r})"
        lines.append(f"  {loc}: {err['msg']}{suffix}")
    return "\n".join(lines)
