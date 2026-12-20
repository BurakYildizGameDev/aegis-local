"""Platform sürücü arayüzü — TDD-2 §5 "Platform Sürücü Arayüzü", ADR 0002, ADR 0005, ADR 0010, ADR 0017.

Kurallar:
- Orkestratör sürücüyü TEK thread'den çağırır (ADR 0004). Sürücü içindeki arka plan thread'leri
  (log okuyucular) yalnızca iç kuyruğa yazar.
- Her metot `driver.call_timeout_s` süresine uyar; aşarsa `DriverTimeout`. Sonsuz bekleme YASAK.
- Kurtarılabilir hatalar `ActionResult(ok=False, error_code=...)` ile döner; yalnızca kurtarılamaz
  durumlar istisna fırlatır.
- `teardown()` idempotenttir ve `setup()` yarıda kalsa bile güvenle çağrılabilir.
- Arayüzden yalnızca serileştirilebilir core modelleri geçer (ADR 0002): platforma özel nesne yok.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, ClassVar

from aegis.core.canary import StorageScan
from aegis.core.models import (
    Action,
    ActionResult,
    AppInfo,
    AppLogLine,
    Capability,
    DeviceEvent,
    DeviceInfo,
    EntryPoints,
    NetworkSpec,
    Platform,
    PreflightReport,
    ResetLevel,
    ScreenState,
    TargetSpec,
    TelemetrySnapshot,
)

UNSUPPORTED = "UNSUPPORTED"


class BaseDriver(ABC):
    platform: ClassVar[Platform]

    # ---- yaşam döngüsü ----
    @abstractmethod
    def capabilities(self) -> frozenset[Capability]: ...

    @abstractmethod
    def preflight(self) -> PreflightReport:
        """Ortamı yan etkisiz denetler (cihaz bağlı mı, araçlar kurulu mu, sürüm uygun mu)."""

    @abstractmethod
    def device_info(self) -> DeviceInfo: ...

    @abstractmethod
    def setup(self, target: TargetSpec, network: NetworkSpec | None) -> AppInfo:
        """Uygulamayı kurar, cihazı test için hazırlar (ayar değişikliklerini guard'a yazarak)."""

    @abstractmethod
    def launch(self) -> None: ...

    @abstractmethod
    def reset_app_state(self, level: ResetLevel) -> None: ...

    @abstractmethod
    def teardown(self) -> None:
        """Uygulamayı kapatır, cihaz ayarlarını guard'daki değerlere geri yükler."""

    # ---- gözlem ----
    @abstractmethod
    def get_screen(self) -> ScreenState: ...

    @abstractmethod
    def capture_screenshot(self, dest: Path) -> Path: ...

    @abstractmethod
    def collect_telemetry(self) -> TelemetrySnapshot: ...

    @abstractmethod
    def drain_events(self) -> list[DeviceEvent]:
        """Son çağrıdan bu yana biriken cihaz olaylarını döndürür. BLOKLAMAZ."""

    def watch_strings(self, values: tuple[str, ...]) -> None:
        """(v2.1, ADR 0017) Cihaz loglarında aranacak dizeleri (canary'ler) bildirir.

        Eşleşmeler `DeviceEvent(LOG_MATCH)` olarak `drain_events()` ile döner. Her çağrı listeyi
        tamamen değiştirir. Varsayılan: hiçbir şey yapmaz (log okuyamayan sürücüler için).
        """
        return None

    def drain_notices(self) -> list[dict[str, Any]]:
        """(ADR 0018) Son çağrıdan bu yana biriken teknik bildirimler, ör.
        `{"name": "log_stream_restarted", "stream": "crash"}`. Orkestratör bunları `technical` olayı
        olarak yazar; oracle'lara gitmez. BLOKLAMAZ. Varsayılan: bildirim yok."""
        return []

    def drain_log_lines(self) -> list[AppLogLine]:
        """(A9, ADR 0022) Son çağrıdan bu yana hedef uygulamanın log satırları (kanıt log penceresi).
        BLOKLAMAZ; sürücü kendi içinde sınırlı tutar. Varsayılan: log okunamıyor (boş)."""
        return []

    def scan_storage(self, values: tuple[str, ...]) -> StorageScan:
        """(A7, ADR 0010) Uygulamanın kendi depolamasında (Android: shared_prefs, databases, files)
        verilen değerleri arar. Yalnızca `APP_STORAGE_READ` yeteneği varsa çağrılır; dosya içeriği
        motora taşınmaz, yalnızca eşleşmeler (maskelenmiş alıntıyla) döner. Varsayılan: desteklenmiyor."""
        return StorageScan(supported=False)

    def reconnect(self) -> bool:
        """(A6) Sürücü yanıt vermiyorsa bağlantıyı yeniler (Android: uiautomator2 sunucusu). Başarılıysa
        True. Varsayılan: yenilenecek bir bağlantı yok → False (kurtarma merdiveni koşuyu bitirir)."""
        return False

    def release_network(self) -> None:
        """(A13, ADR 0029) Koşu sürerken cihazı proxy'den ayırıp doğrudan ağa döndürür: proxy süreci ölürse
        uygulama koşunun kalanında ağsız kalmasın. Yinelenebilir. Varsayılan: yapılacak bir şey yok."""
        return None

    def entry_points(self) -> EntryPoints:
        """(W8, ADR 0046) Kurulumdan sonra çağrılır: uygulamanın sistemde kayıtlı protokol şemaları ve dosya
        türleri. Salt okunur, yan etkisiz. Varsayılan: bilinmiyor (boş)."""
        return EntryPoints()

    # ---- eylem ----
    @abstractmethod
    def perform(self, action: Action) -> ActionResult:
        """Desteklenmeyen ActionType için `ActionResult(ok=False, error_code=UNSUPPORTED)`."""

    # ---- yardımcı ----
    def supports(self, *caps: Capability) -> bool:
        available = self.capabilities()
        return all(c in available for c in caps)
