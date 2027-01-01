"""Çekirdek sözleşme modelleri — TDD-2 §5 "Çekirdek Veri Modelleri".

Bu dosyadaki modeller platformdan bağımsızdır ve sürücü arayüzünden geçen her şeyi tanımlar
(ADR 0002). Alan EKLEMEK serbesttir; silmek, yeniden adlandırmak veya anlamını değiştirmek
ADR + SCHEMA_VERSION artışı gerektirir.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1.0"


class ContractModel(BaseModel):
    """Tüm sözleşme modellerinin tabanı: bilinmeyen alanları reddeder, değişmezdir."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# Geriye dönük takma ad: TDD metnindeki kod örnekleri `_Model` adını kullanır.
_Model = ContractModel


# ---------------------------------------------------------------- Platform & Yetenek
class Platform(StrEnum):
    ANDROID = "android"
    WINDOWS = "windows"
    IOS = "ios"
    FAKE = "fake"  # testler için bellek içi sahte uygulama


class Capability(StrEnum):
    UI_TREE = "ui_tree"  # erişilebilirlik ağacı okunabiliyor
    SCREENSHOT = "screenshot"
    TAP = "tap"
    LONG_PRESS = "long_press"
    INPUT_TEXT = "input_text"
    CLEAR_TEXT = "clear_text"
    SWIPE = "swipe"
    SCROLL = "scroll"
    BACK = "back"
    KEY_EVENT = "key_event"
    HARDWARE_KEYS = "hardware_keys"  # keşifte ses ve yön tuşları denenebilir (ADR 0099)
    ROTATE = "rotate"
    BACKGROUND_FOREGROUND = "background_foreground"
    RAPID_TAP = "rapid_tap"  # sürücü içinde zamanlamalı ardışık dokunma
    RESET_RESTART = "reset_restart"
    RESET_CLEAR_DATA = "reset_clear_data"
    RESET_REINSTALL = "reset_reinstall"
    RESET_SNAPSHOT = "reset_snapshot"  # emülatör / VM anlık görüntüsü
    NETWORK_PROXY = "network_proxy"
    MEMORY_METRICS = "memory_metrics"
    CPU_METRICS = "cpu_metrics"
    CRASH_EVENTS = "crash_events"
    EXIT_REASON = "exit_reason"  # Android ApplicationExitInfo, Windows exit code/WER
    DEEP_LINK = "deep_link"
    COMPONENT_LAUNCH = "component_launch"  # Android exported Activity/Service/Receiver
    APP_STORAGE_READ = "app_storage_read"  # Android run-as, Windows AppData
    HANDLE_METRICS = "handle_metrics"  # Windows handle/GDI sayaçları
    MEMORY_PRESSURE = "memory_pressure"  # bellek baskısı bildirimi (Android send-trim-memory)
    PROCESS_KILL = "process_kill"  # arka plandaki hedef süreci öldür + son görevden geri dön
    SETTING_CHANGE = "setting_change"  # sistem temasını ya da yazı boyutunu guard'lı değiştir (ADR 0093)
    # (W8, ADR 0046) Windows stres komutları (`ActionType.SYSTEM`)
    WINDOW_RESIZE = "window_resize"  # pencereyi uç boyutlara getir
    DPI_CHANGE = "dpi_change"  # pencereye DPI değişimi bildir (WM_DPICHANGED)
    THEME_CHANGE = "theme_change"  # açık/koyu uygulama temasını guard'lı değiştir
    SECOND_INSTANCE = "second_instance"  # uygulamanın ikinci örneğini başlat
    CLIPBOARD = "clipboard"  # panoya metin koyup odaktaki alana yapıştır (pano geri yüklenir)


# ---------------------------------------------------------------- UI
class Bounds(ContractModel):
    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def center(self) -> tuple[int, int]:
        return ((self.x1 + self.x2) // 2, (self.y1 + self.y2) // 2)

    @property
    def area(self) -> int:
        return max(0, self.x2 - self.x1) * max(0, self.y2 - self.y1)

    @property
    def is_valid(self) -> bool:
        return self.x2 > self.x1 and self.y2 > self.y1


class ElementType(StrEnum):
    BUTTON = "button"
    INPUT = "input"
    TEXT = "text"
    IMAGE = "image"
    LIST = "list"
    CHECKBOX = "checkbox"
    SWITCH = "switch"
    WEBVIEW = "webview"
    CONTAINER = "container"
    UNKNOWN = "unknown"


class Locator(ContractModel):
    """Bir öğeyi FARKLI koşularda yeniden bulmak için gereken bilgi.

    Çözümleme önceliği: resource_id → content_desc → (class_name + text) → structural_path → bounds.
    """

    resource_id: str | None = None  # Android: resource-id, Windows: AutomationId
    content_desc: str | None = None  # Android: content-desc, Windows: Name (yardımcı)
    text: str | None = None
    class_name: str  # Android: android.widget.Button, Windows: ControlType
    structural_path: str  # kökten indeks yolu, örn. "0/1/3/0"
    bounds: Bounds  # SON çare; ekran boyutu değişince güvenilmez


class UIElement(ContractModel):
    element_id: str  # ekran içinde kararlı kimlik = hash(locator alanları)
    element_type: ElementType
    text: str = ""
    hint: str = ""  # placeholder / hint text
    content_desc: str = ""
    bounds: Bounds
    clickable: bool = False
    long_clickable: bool = False
    editable: bool = False
    scrollable: bool = False
    checkable: bool = False
    checked: bool = False
    enabled: bool = True
    focused: bool = False
    password: bool = False
    locator: Locator
    attributes: dict[str, Any] = Field(default_factory=dict)  # platforma özel ham alanlar


class ScreenState(ContractModel):
    screen_hash: str  # yapısal soyutlama hash'i
    abstraction_level: int  # hash hangi soyutlama seviyesiyle üretildi
    foreground_app: str  # Android: paket adı, Windows: süreç adı
    window_name: str = ""  # Android: Activity, Windows: pencere başlığı
    is_target_app: bool  # ön plandaki uygulama hedef mi?
    elements: tuple[UIElement, ...]
    tree_available: bool = True  # False → canvas/oyun; koordinat moduna geç
    secure_window: bool = False  # FLAG_SECURE vb. nedeniyle ekran görüntüsü siyah
    captured_at: float  # RunContext.clock zamanı
    # (W9, ADR 0047) Hedef pencerenin ekran koordinatlarındaki alanı (Windows) ya da yan
    # dönmüş oyun ekranı (Android, iOS); None → bütün ekran.
    # Kör modun dokunma ızgarası bu alanın içine kurulur.
    viewport: Bounds | None = None
    raw_tree_ref: str | None = None  # kanıt deposundaki ham XML/JSON kimliği


# ---------------------------------------------------------------- Aksiyon
class ActionType(StrEnum):
    TAP = "tap"
    LONG_PRESS = "long_press"
    INPUT_TEXT = "input_text"
    CLEAR_TEXT = "clear_text"
    SWIPE = "swipe"
    SCROLL = "scroll"
    BACK = "back"
    KEY = "key"
    ROTATE = "rotate"
    BACKGROUND = "background"
    FOREGROUND = "foreground"
    RAPID_TAP = "rapid_tap"
    LAUNCH = "launch"
    RESET = "reset"
    WAIT = "wait"
    OPEN_DEEP_LINK = "open_deep_link"
    START_COMPONENT = "start_component"
    # Platforma özgü sistem komutu: `params.command` ∈ SYSTEM_COMMANDS (TDD-1 §9; ADR 0021).
    SYSTEM = "system"


# `ActionType.SYSTEM` komutları ve gerektirdikleri yetenek.
SYSTEM_COMMANDS: dict[str, str] = {
    "trim_memory": "memory_pressure",  # params.level: RUNNING_CRITICAL, BACKGROUND, COMPLETE…
    "kill_background": "process_kill",  # yalnızca hedef ARKA PLANDAYKEN; önde ise reddedilir
    "change_setting": "setting_change",  # params.setting: "theme" | "font_size"; params.restore: geri al
    # (W8, ADR 0046) Windows
    "resize": "window_resize",  # params.size: "min" | "max" | "restore" | [genişlik, yükseklik]
    "dpi_change": "dpi_change",  # params.dpi: 96…480
    "theme_toggle": "theme_change",  # açık ↔ koyu; ikinci çağrı geri alır, teardown her durumda geri yükler
    "second_instance": "second_instance",  # params.wait_ms; yeni örnek(ler) sonra kapatılır
    "paste": "clipboard",  # payload = yapıştırılacak metin; hedef = odaklanacak alan (isteğe bağlı)
}


ActionOrigin = Literal[
    "explorer", "fuzzer", "stress", "chaos", "static", "llm", "replay", "recovery", "setup_flow"
]


class Action(ContractModel):
    action_id: str  # "A000123" — koşu içinde sıralı
    type: ActionType
    target: Locator | None = None
    payload: str | None = None  # metin girdisi, deep link URI vb.
    payload_id: str | None = None  # payload kütüphanesindeki kimlik (replay için)
    params: dict[str, Any] = Field(default_factory=dict)
    # örn. rapid_tap: {"count": 20, "interval_ms": 50}; swipe: {"direction": "up", "duration_ms": 300}
    origin: ActionOrigin
    screen_hash_before: str | None = None


TRIM_LEVEL_SPENT = "TRIM_LEVEL_SPENT"  # süreç bu bellek bildirimini ya da daha ağırını zaten aldı


class ActionResult(ContractModel):
    action_id: str
    ok: bool
    error_code: str | None = None  # "ELEMENT_NOT_FOUND", "TIMEOUT", "APP_NOT_RUNNING", "UNSUPPORTED", ...
    error_detail: str | None = None
    resolved_bounds: Bounds | None = None  # locator gerçekte nereye çözüldü
    resolved_by: str | None = None  # "resource_id" | "text" | "structural_path" | "bounds"
    text_after: str | None = None  # INPUT_TEXT sonrası alanın geri okunan değeri
    achieved: dict[str, Any] = Field(default_factory=dict)
    # (v2.1) gerçekleşen parametreler; örn. rapid_tap {"intervals_ms": [52, 48, 61, ...]}
    started_at: float
    ended_at: float


# ---------------------------------------------------------------- Telemetri & Cihaz Olayları
class AppLogLine(ContractModel):
    """(A9, ADR 0022) Hedef uygulamanın bir log satırı — kanıt log penceresi için. `timestamp` motor
    saatindedir; `text` biçimlenmiş satırdır (Android: `I/Tag(pid): mesaj`), maskelenmemiş."""

    timestamp: float
    text: str


class TelemetrySnapshot(ContractModel):
    timestamp: float
    process_alive: bool
    pid: int | None
    in_foreground: bool
    cpu_percent: float | None = None
    memory_kb: int | None = None  # Android: TOTAL PSS, Windows: Private Bytes / RSS
    metrics: dict[str, float] = Field(default_factory=dict)
    # örn. {"java_heap_kb":..., "native_heap_kb":..., "threads":..., "activities":...}


class DeviceEventType(StrEnum):
    CRASH_MANAGED = "crash_managed"  # Java/Kotlin/.NET yakalanmamış istisna
    CRASH_NATIVE = "crash_native"  # SIGSEGV, SIGABRT, access violation
    ANR = "anr"  # Android ANR / Windows "Not Responding"
    PROCESS_DIED = "process_died"  # sebebi bilinmeyen ölüm, PID değişimi
    OOM_KILL = "oom_kill"
    EXIT_INFO = "exit_info"  # sistemden okunan resmi çıkış sebebi
    SYSTEM_DIALOG = "system_dialog"  # "uygulama durdu", izin diyaloğu vb.
    LEFT_TARGET_APP = "left_target_app"  # uygulama dışına çıkıldı (tarayıcı, ayarlar)
    LOG_MATCH = "log_match"  # canary veya hassas desen log'da görüldü
    STRICT_MODE = "strict_mode"  # (opsiyonel) StrictMode ihlali


class DeviceEvent(ContractModel):
    type: DeviceEventType
    timestamp: float  # host saatine çevrilmiş zaman
    pid: int | None = None
    summary: str  # tek satır özet
    raw: str = ""  # ham metin (en fazla 64 KB, kesilirse not düşülür)
    metadata: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------- Hedef & Ortam
class TargetSpec(ContractModel):
    artifact_path: Path
    platform: Platform
    app_id: str | None = None  # Android paket adı; None → statikten çıkar
    extra_artifacts: tuple[Path, ...] = ()  # split APK'lar
    launch_args: tuple[str, ...] = ()


class NetworkMode(StrEnum):
    NONE = "none"
    SYSTEM_PROXY = "system_proxy"  # Android global http_proxy
    WIREGUARD = "wireguard"  # mitmproxy WireGuard modu (proxy'yi yok sayan uygulamalar)
    LOCAL_CAPTURE = "local_capture"  # mitmproxy local capture (Windows masaüstü)


class NetworkSpec(ContractModel):
    mode: NetworkMode
    proxy_host: str
    proxy_port: int
    ca_cert_path: Path | None = None
    app_only: bool = False  # (W13) proxy yalnız test edilen uygulamaya verildi: gelen trafik onundur


class AppInfo(ContractModel):
    app_id: str
    version_name: str | None = None
    version_code: str | None = None
    launcher_entry: str | None = None  # Android launcher Activity
    declared_screens: tuple[str, ...] = ()  # Android: manifest Activity listesi (kapsama ölçümü)
    debuggable: bool | None = None
    network_access: bool | None = None  # False: sistem uygulamaya ağ izni vermiyor (Android: INTERNET yok)


class EntryPoints(ContractModel):
    """(W8, ADR 0046) Uygulamanın sistemde kayıtlı giriş noktaları: sürücü çalışma anında bulur (Windows:
    `HKCU`/`HKLM\\Software\\Classes` altında komutu hedef ikiliyi gösteren protokol şemaları ve dosya
    uzantıları; MSIX paketinde paket bildirimi). Yalnızca okunur; kayıt defterine yazılmaz."""

    schemes: tuple[str, ...] = ()  # küçük harf, "://" olmadan: "aegisnotes"
    file_types: tuple[str, ...] = ()  # küçük harf, noktalı: ".aegisnote"
    # şema ya da uzantı → kayıtlı açma komutu şablonu (ör. '"C:\\x\\app.exe" --url "%1"'); bilgi amaçlı
    commands: dict[str, str] = Field(default_factory=dict)


class DeviceInfo(ContractModel):
    platform: Platform
    device_id: str
    os_version: str
    api_level: int | None = None
    model: str = ""
    abi: str = ""
    screen_width: int
    screen_height: int
    density_dpi: int | None = None  # 1 dp = density_dpi / 160 piksel; bilinmiyorsa None
    is_emulator: bool
    is_rooted: bool | None = None
    clock_offset_ms: float = 0.0  # cihaz_saati - host_saati


class ResetLevel(StrEnum):
    RESTART = "restart"  # süreci öldür + başlat
    CLEAR_DATA = "clear_data"  # uygulama verisini sil (giriş durumu kaybolur)
    REINSTALL = "reinstall"
    SNAPSHOT = "snapshot"  # emülatör/VM anlık görüntüsüne dön


class PreflightCheck(ContractModel):
    name: str
    ok: bool
    severity: Literal["blocker", "warning", "info"]
    detail: str
    fix_hint: str | None = None


class PreflightReport(ContractModel):
    checks: tuple[PreflightCheck, ...]

    @property
    def blocked(self) -> bool:
        return any(c.severity == "blocker" and not c.ok for c in self.checks)
