"""Sahte uygulama modeli — TDD-1 §12.5.

YAML ile ekranlar, öğeler, geçişler ve ENJEKTE EDİLMİŞ HATALAR tanımlanır. Motor, oracle'lar ve
raporlayıcı gerçek cihaz olmadan bu modelle saniyeler içinde test edilir.

    app_id: com.aegis.fake.notes
    start: home
    screens:
      home:
        window: .MainActivity
        elements:
          - {id: add, type: button, text: "Yeni Not", goto: editor}
      editor:
        elements:
          - {id: title, type: input}
          - {id: save, type: button, text: "Kaydet", goto: home}
    bugs:
      - {id: B1, when: {screen: home, rotate: true}, then: crash_managed,
         exception: java.lang.IllegalStateException}
      - {when: {screen: editor, input: {element: title, length_gt: 5000}}, then: crash_managed,
         exception: java.lang.IllegalArgumentException}
      - {when: {screen: editor, rapid_tap: {element: save, count_gt: 3}}, then: duplicate_request,
         endpoint: "POST /notes"}
    telemetry: {base_kb: 50000, per_action_kb: 0}

Bir `when` koşulu `screen` ve en fazla bir tetikleyici içerir: `tap`, `input`, `rapid_tap`,
`rotate`, `background`, `visit_count_gt`, `launch`. İsteğe bağlı `flag` koşulu hatayı yalnızca o
kalıcı bayrak açıkken tetikler.

A6 eklentileri (keşif/kurtarma senaryoları):
- Kalıcı bayraklar ("disk"): öğe `sets_flag` / `clears_flag` / `toggles_flag`; RESTART'ta kalır,
  CLEAR_DATA/REINSTALL/SNAPSHOT'ta silinir. `start_if: {logged_in: home}` → bayrak açıksa başlangıç
  ekranı farklıdır (oturum hatırlanır).
- `opens_app: com.android.chrome` → dokunma dış uygulamayı öne getirir; BACK/FOREGROUND geri döner.
- Ekran `back_blocked: true` → BACK etkisiz (donuk ekran senaryosu).
- Öğe `requires_input: {element: password, equals: "s3cret"}` → yalnızca o alana o değer girildiyse
  `goto`/bayrak uygulanır (zorunlu giriş).

A7 eklentileri (fuzz/gizlilik senaryoları):
- Alan `max_length: 5000` → girilen metin kesilir (`text_after` kısa döner; INP-LEN-001 negatifi).
- Düğme `logs_inputs: true` → dokunulunca ekrandaki girdileri "loga yazar" (T07 benzeri); izlenen
  dizeler `LOG_MATCH` olur. `stores_inputs: {file: shared_prefs/login.xml, encrypted: false}` →
  girdileri o dosyaya yazar (T08 benzeri); `encrypted: true` ise yalnızca özetleri (negatif kontrol).
  Depolama CLEAR_DATA/REINSTALL/SNAPSHOT'ta silinir; `scan_storage` bu dosyalarda arar.
- Hata koşulu `when: {screen: editor, tap: save, field: {element: title, length_gt: 5000}}` →
  hata yalnızca form gönderilirken alan o durumdaysa tetiklenir.
- Model `debuggable: false` → `APP_STORAGE_READ` yeteneği yok.
- Öğe `finish: true` → `goto` ile geçerken bulunulan ekran yığından çıkar (giriş ekranı gibi): BACK
  geri dönmez, kök ekrandan uygulama dışına çıkar.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from aegis.core.errors import ConfigError

ElementKind = Literal["button", "input", "text", "list", "checkbox", "switch", "image"]
BugEffect = Literal["crash_managed", "crash_native", "anr", "process_died", "oom_kill", "duplicate_request"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RequiredInput(_Strict):
    element: str
    equals: str


class StoreSpec(_Strict):
    file: str  # ör. shared_prefs/login.xml, databases/notes.db, files/draft.txt
    encrypted: bool = False


class FakeElement(_Strict):
    id: str
    type: ElementKind = "button"
    text: str = ""
    hint: str = ""
    goto: str | None = None  # TAP / LONG_PRESS sonrası gidilecek ekran
    password: bool = False
    sets_flag: str | None = None
    clears_flag: str | None = None
    toggles_flag: str | None = None
    opens_app: str | None = None  # dokunma bu dış uygulamayı öne getirir
    requires_input: RequiredInput | None = None
    max_length: int | None = Field(default=None, gt=0)  # input: bu uzunlukta kesilir
    logs_inputs: bool = False  # dokunulunca ekrandaki girdiler loga yazılır
    stores_inputs: StoreSpec | None = None  # dokunulunca girdiler bu dosyaya yazılır
    finish: bool = False  # goto sırasında bulunulan ekran yığından çıkar (Activity.finish())

    @property
    def clickable(self) -> bool:
        return self.type in {"button", "list", "checkbox", "switch", "image"}

    @property
    def editable(self) -> bool:
        return self.type == "input"


class FakeScreen(_Strict):
    window: str = ""  # Android: Activity adı; boşsa ekran adı
    elements: tuple[FakeElement, ...] = ()
    leak_kb: int = 0  # her ziyarette kalıcı bellek artışı (sızıntı benzetimi)
    back_blocked: bool = False  # BACK etkisiz


class InputTrigger(_Strict):
    element: str
    length_gt: int | None = None
    contains: str | None = None

    @model_validator(mode="after")
    def _one_condition(self) -> Self:
        if (self.length_gt is None) == (self.contains is None):
            raise ValueError("input tetikleyicisi length_gt veya contains'ten tam olarak birini içermeli")
        return self


class RapidTapTrigger(_Strict):
    element: str
    count_gt: int = Field(ge=1)


class When(_Strict):
    screen: str
    tap: str | None = None  # öğe kimliği
    input: InputTrigger | None = None
    rapid_tap: RapidTapTrigger | None = None
    rotate: bool = False
    background: bool = False
    visit_count_gt: int | None = None
    launch: bool = False
    flag: str | None = None  # yalnızca bu kalıcı bayrak açıkken
    field: InputTrigger | None = None  # (tap ile) gönderim anında alanın değeri bu koşulu sağlıyorsa
    rotate_after_tap: str | None = None  # bu öğeye dokunduktan hemen sonra döndürme (işlem sırasında)
    restore: bool = False  # süreç ölümünden sonra bu ekran geri yüklenirken (son görevden dönüş)
    component_missing_extra: str | None = None  # ekran START_COMPONENT ile bu extra olmadan açılınca
    link_contains: str | None = None  # ekran, adresinde bu metin geçen deep link ile açılınca

    @model_validator(mode="after")
    def _single_trigger(self) -> Self:
        triggers = [
            self.tap is not None,
            self.input is not None,
            self.rapid_tap is not None,
            self.rotate,
            self.background,
            self.visit_count_gt is not None,
            self.launch,
            self.rotate_after_tap is not None,
            self.restore,
            self.component_missing_extra is not None,
            self.link_contains is not None,
        ]
        if sum(triggers) != 1:
            raise ValueError("when tam olarak bir tetikleyici içermeli")
        if self.field is not None and self.tap is None:
            raise ValueError("field koşulu yalnızca tap tetikleyicisiyle kullanılır")
        return self


class FakeBug(_Strict):
    id: str = ""
    when: When
    then: BugEffect
    exception: str = "java.lang.RuntimeException"
    message: str = ""
    endpoint: str | None = None  # duplicate_request için "POST /notes"


class TelemetryCurve(_Strict):
    base_kb: int = Field(default=50_000, ge=0)
    per_action_kb: int = 0


class FakeBackground(_Strict):
    """Ekranı olmayan bileşen (service/receiver)."""

    missing_extra: str | None = None  # bu extra yoksa süreç çöker
    exception: str = "java.lang.NullPointerException"
    message: str = ""
    restarts: bool = False  # çöken servisi sistem, durdurulmadan önce bir kez daha başlatıp çökertir


class FakeProvider(_Strict):
    component: str
    rows: int = 0
    columns: tuple[str, ...] = ("_id",)
    sql: bool = False  # projection SQL'e aynen konuyor
    files: Literal["none", "safe", "traversal"] = "none"
    paths: tuple[str, ...] | None = None  # verilirse diğer yollar istisna fırlatır


class FakeAppModel(_Strict):
    app_id: str = "com.aegis.fake"
    version_name: str = "1.0"
    debuggable: bool = True  # False → uygulama depolaması okunamaz (APP_STORAGE_READ yok)
    start: str
    start_if: dict[str, str] = Field(default_factory=dict)  # bayrak → başlangıç ekranı (ilk eşleşen)
    screens: dict[str, FakeScreen]
    bugs: tuple[FakeBug, ...] = ()
    deep_links: dict[str, str] = Field(default_factory=dict)  # URI öneki → ekran
    components: dict[str, str] = Field(default_factory=dict)  # bileşen adı → ekran
    background: dict[str, FakeBackground] = Field(default_factory=dict)  # service/receiver adı → davranış
    providers: dict[str, FakeProvider] = Field(default_factory=dict)  # authority → davranış
    open_redirect: str | None = None  # deep link'te bu sorgu parametresindeki adres dış uygulamada açılır
    telemetry: TelemetryCurve = Field(default_factory=TelemetryCurve)
    screen_width: int = 1080
    screen_height: int = 2400
    density_dpi: int | None = None
    action_cost_ms: int = Field(default=120, ge=0)  # her aksiyonun sanal süresi
    launch_cost_ms: int = Field(default=800, ge=0)

    @model_validator(mode="after")
    def _references_exist(self) -> Self:
        names = set(self.screens)
        if self.start not in names:
            raise ValueError(f"start ekranı tanımsız: {self.start!r}")
        for name, screen in self.screens.items():
            ids = [e.id for e in screen.elements]
            if len(ids) != len(set(ids)):
                raise ValueError(f"{name}: öğe kimlikleri benzersiz olmalı")
            for element in screen.elements:
                if element.goto is not None and element.goto not in names:
                    raise ValueError(f"{name}.{element.id}: goto tanımsız ekrana: {element.goto!r}")
        for target in (*self.deep_links.values(), *self.components.values(), *self.start_if.values()):
            if target not in names:
                raise ValueError(f"tanımsız ekran: {target!r}")
        for index, bug in enumerate(self.bugs):
            if bug.when.screen not in names:
                raise ValueError(f"bugs[{index}]: tanımsız ekran {bug.when.screen!r}")
            element_ids = {e.id for e in self.screens[bug.when.screen].elements}
            referenced = [
                ref
                for ref in (
                    bug.when.tap,
                    bug.when.input.element if bug.when.input else None,
                    bug.when.rapid_tap.element if bug.when.rapid_tap else None,
                    bug.when.field.element if bug.when.field else None,
                )
                if ref is not None
            ]
            for ref in referenced:
                if ref not in element_ids:
                    raise ValueError(f"bugs[{index}]: {bug.when.screen} ekranında öğe yok: {ref!r}")
            if bug.then == "duplicate_request" and not bug.endpoint:
                raise ValueError(f"bugs[{index}]: duplicate_request için endpoint gerekli")
        return self


def load_app_model(path: Path) -> FakeAppModel:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"sahte uygulama modeli bulunamadı: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: YAML ayrıştırılamadı: {exc}") from exc
    try:
        return FakeAppModel.model_validate(data)
    except ValidationError as exc:
        details = "; ".join(f"{'.'.join(map(str, e['loc'])) or '<kök>'}: {e['msg']}" for e in exc.errors())
        raise ConfigError(f"{path}: geçersiz sahte uygulama modeli: {details}") from exc
