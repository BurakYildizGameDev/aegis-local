"""UI ağacı okuma ve normalizasyon — TDD-2 §6.5.

`parse_screen()` / `parse_hierarchy()` SAF fonksiyonlardır (fixture XML'leriyle test edilir);
`UiReader` cihazdan XML'i okur (uiautomator2 → yedek `uiautomator dump`), ön plan uygulamayı bulur ve
`ScreenState` üretir.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from functools import partial
from typing import Any, Protocol
from xml.etree import ElementTree

from aegis.core.errors import DriverError, DriverTimeout
from aegis.core.models import Bounds, ElementType, Locator, UIElement
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.file_picker import PACKAGES as DOCUMENTS_UI_PACKAGES
from aegis.drivers.android.system_dialogs import SETTINGS, VPN_DIALOGS
from aegis.drivers.locator import element_id_for as element_id_for

_BOUNDS = re.compile(r"^\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]$")
_FOCUS = re.compile(r"mCurrentFocus=Window\{\S+ \S+ (?P<pkg>[\w.]+)/(?P<act>[\w.$]+)\}")

# Diyalog paketleri ağaçta her zaman tutulur (izin/çökme/VPN diyaloglarını tanımak için).
SYSTEM_DIALOG_PACKAGES = frozenset(
    {
        "android",
        "com.google.android.permissioncontroller",
        "com.android.permissioncontroller",
        VPN_DIALOGS,
        SETTINGS,
    }
    | DOCUMENTS_UI_PACKAGES
)

# (sınıf sonekleri, tip) — ilk eşleşen kazanır (TDD-2 §6.5 tablosu).
_TYPE_TABLE: tuple[tuple[tuple[str, ...], ElementType], ...] = (
    (
        ("EditText", "AutoCompleteTextView", "TextInputEditText", "SearchView$SearchAutoComplete"),
        ElementType.INPUT,
    ),
    (("Button", "ImageButton", "FloatingActionButton", "MaterialButton", "Chip"), ElementType.BUTTON),
    (("CheckBox", "CheckedTextView"), ElementType.CHECKBOX),
    (("Switch", "SwitchCompat", "SwitchMaterial", "ToggleButton"), ElementType.SWITCH),
    (("RecyclerView", "ListView", "GridView", "ScrollView", "ViewPager"), ElementType.LIST),
    (("WebView",), ElementType.WEBVIEW),
    (("ImageView",), ElementType.IMAGE),
    (("TextView",), ElementType.TEXT),
)
_CONTAINER_SUFFIXES = ("ViewGroup", "Layout", "FrameLayout", "LinearLayout", "RelativeLayout", "ComposeView")
_CANVAS_CLASSES = ("android.view.View", "android.view.SurfaceView", "android.view.TextureView")
_BOOL_ATTRS = {
    "clickable": "clickable",
    "long-clickable": "long_clickable",
    "scrollable": "scrollable",
    "checkable": "checkable",
    "checked": "checked",
    "enabled": "enabled",
    "focused": "focused",
    "password": "password",
}


def element_type_for(class_name: str, clickable: bool) -> ElementType:
    short = class_name.rsplit(".", 1)[-1]
    for suffixes, element_type in _TYPE_TABLE:
        if short in suffixes or any(short.endswith(s) for s in suffixes):
            return element_type
    if short == "View" and clickable:
        return ElementType.BUTTON  # Compose düğmeleri genelde android.view.View görünür
    if short.endswith(_CONTAINER_SUFFIXES) or short in {"View", "ViewPager2"}:
        return ElementType.CONTAINER
    return ElementType.UNKNOWN


def parse_bounds(value: str) -> Bounds | None:
    match = _BOUNDS.match(value.strip())
    if not match:
        return None
    x1, y1, x2, y2 = (int(v) for v in match.groups())
    return Bounds(x1=x1, y1=y1, x2=x2, y2=y2)


# `element_id_for` ortak modülden (`drivers/locator.py`) yeniden dışa verilir.


@dataclass(frozen=True)
class ParsedScreen:
    elements: tuple[UIElement, ...]
    tree_available: bool
    packages: frozenset[str]
    rotation: int = 0  # <hierarchy rotation="…">: 0/2 doğal yön, 1/3 yan
    screen_size: tuple[int, int] | None = None  # dökümdeki yöne çevrilmiş ekran boyutu


def oriented(natural: tuple[int, int] | None, rotation: int) -> tuple[int, int] | None:
    """Doğal (rotation=0) boyutu dökümün yönüne çevirir: yan dönüşte genişlik/yükseklik yer değiştirir."""
    if natural is None:
        return None
    return (natural[1], natural[0]) if rotation % 2 else natural


def _visible(bounds: Bounds, screen: tuple[int, int] | None) -> bool:
    if not bounds.is_valid:
        return False
    if screen is None:
        return True
    width, height = screen
    return bounds.x2 > 0 and bounds.y2 > 0 and bounds.x1 < width and bounds.y1 < height


def _hidden_input(element: UIElement) -> bool:
    """Oyun motorunun klavye için çizim yüzeyinin altına koyduğu, kullanıcının görmediği alan (Godot): adı,
    metni, ipucu ve açıklaması yoktur. Yalnız böyle alanı olan ekran formdan değil çizimden oluşur."""
    return element.editable and not (
        element.text or element.hint or element.content_desc or element.locator.resource_id
    )


def parse_screen(
    xml: str,
    target_package: str,
    allowed_foreign: Iterable[str] = (),
    screen: tuple[int, int] | None = None,
) -> ParsedScreen:
    """XML → öğeler. Hedef + izinli yabancı + sistem diyaloğu paketleri tutulur; görünmezler atlanır.

    `screen` cihazın DOĞAL yöndeki boyutudur; dökümün `rotation` değerine göre çevrilir. (Önce
    çevrilmeden kullanılıyordu: cihaz/uygulama yatayken sağdaki öğeler "ekran dışı" sanılıp
    atılıyordu — A5'te emülatörde ölçüldü.)
    """
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise DriverError(f"UI ağacı XML'i ayrıştırılamadı: {exc}") from exc
    rotation_attr = root.get("rotation", "0")
    rotation = int(rotation_attr) if rotation_attr.isdigit() else 0
    screen = oriented(screen, rotation)
    keep = {target_package, *allowed_foreign, *SYSTEM_DIALOG_PACKAGES}
    elements: list[UIElement] = []
    packages: set[str] = set()
    canvas_cover = False
    screen_area = (screen[0] * screen[1]) if screen else 0

    def walk(node: ElementTree.Element, path: tuple[str, ...]) -> None:
        nonlocal canvas_cover
        for child_pos, child in enumerate(node.findall("node")):
            index = child.get("index") or str(child_pos)
            child_path = (*path, index)
            package = child.get("package", "")
            packages.add(package)
            bounds = parse_bounds(child.get("bounds", ""))
            if package in keep and bounds is not None and _visible(bounds, screen):
                element = _element(child, bounds, "/".join(child_path))
                if element is not None:
                    elements.append(element)
                if (
                    package == target_package
                    and child.get("class") in _CANVAS_CLASSES
                    and screen_area
                    and bounds.area >= 0.6 * screen_area
                    and not child.findall("node")
                ):
                    canvas_cover = True
            walk(child, child_path)

    walk(root, ())
    threshold = 0.01 * screen_area if screen_area else 0
    interactive = [
        e
        for e in elements
        if e.attributes.get("package") == target_package
        and (e.clickable or e.editable or e.scrollable or e.long_clickable or e.checkable)
        and e.bounds.area > threshold
    ]
    if canvas_cover and all(_hidden_input(e) for e in interactive):
        interactive = []
    tree_available = bool(interactive) or not canvas_cover
    return ParsedScreen(
        tuple(elements), tree_available, frozenset(p for p in packages if p), rotation, screen
    )


def parse_hierarchy(
    xml: str, target_package: str, allowed_foreign: Iterable[str] = (), screen: tuple[int, int] | None = None
) -> list[UIElement]:
    return list(parse_screen(xml, target_package, allowed_foreign, screen).elements)


def _element(node: ElementTree.Element, bounds: Bounds, path: str) -> UIElement | None:
    flags = {field: node.get(attr) == "true" for attr, field in _BOOL_ATTRS.items()}
    if node.get("enabled") is None:
        flags["enabled"] = True
    class_name = node.get("class", "")
    element_type = element_type_for(class_name, flags["clickable"])
    editable = (
        element_type is ElementType.INPUT
        or node.get("editable") == "true"
        or ("Edit" in class_name and node.get("focusable") == "true")
    )
    # Uygulama alanı elle yazmaya kapatmış (ör. dokununca takvim açan tarih alanı): kullanıcı buraya yazamaz.
    # Erişilebilirlikle metin yazmak, kimsenin yaşamayacağı çökmeler üretiyordu (ADR 0104).
    picker = editable and node.get("focusable") == "false"
    if picker:
        editable = False
        element_type = ElementType.BUTTON if flags["clickable"] else ElementType.TEXT
    elif editable:
        element_type = ElementType.INPUT
    text = node.get("text", "")
    hint = node.get("hint", "")
    if editable and hint and text == hint:
        text = ""  # boş alan ipucunu metin olarak raporlar (showingHintText)
    desc = node.get("content-desc", "")
    resource_id = node.get("resource-id") or None
    progress = class_name.endswith("ProgressBar")  # Compose göstergeleri de bu sınıfla görünür
    interesting = (
        any(flags[f] for f in ("clickable", "long_clickable", "scrollable", "checkable"))
        or editable
        or text
        or desc
        or resource_id
        or element_type in {ElementType.LIST, ElementType.WEBVIEW, ElementType.IMAGE}
        or progress
    )
    if not interesting:
        return None  # anonim kap: gürültü
    if element_type is ElementType.CONTAINER:
        if text and not flags["clickable"]:
            element_type = ElementType.TEXT  # Compose/WebView metni android.view.View olarak gelir
        elif (resource_id or "").startswith("android:id/") and not (text or desc or flags["clickable"]):
            return None  # çerçeve kapları (android:id/content, navigationBarBackground): gürültü
    locator = Locator(
        resource_id=resource_id,
        content_desc=desc or None,
        # Girdiyle değişen metin kimlik olamaz: düzenlenebilir alanların metni locator'a yazılmaz.
        text=None if editable or picker or flags["password"] or not text else text,
        class_name=class_name,
        structural_path=path,
        bounds=bounds,
    )
    attributes: dict[str, Any] = {"package": node.get("package", "")}
    if node.get("focusable") == "true":
        attributes["focusable"] = True
    if progress:
        attributes["progress"] = True
    if node.get("selected") == "true":
        attributes["selected"] = True
    return UIElement(
        element_id=element_id_for(locator),
        element_type=element_type,
        text=text,
        hint=hint,
        content_desc=desc,
        bounds=bounds,
        editable=editable,
        locator=locator,
        attributes=attributes,
        **flags,
    )


# ---------------------------------------------------------------- ekran kimliği (A6 öncesi L1)
def l1_screen_hash(package: str, window: str, elements: Sequence[UIElement]) -> str:
    """L1 soyutlama (TDD-1 §ekran soyutlama): pencere + etkileşimli öğelerin (sınıf, id) kümesi.

    Liste öğeleri 3'te kesilir; metin ve sınırlar dahil değildir. Tam soyutlama motoru A6'da
    (`engine/screen_abstraction.py`) gelir.
    """
    counts = Counter(
        (e.locator.class_name, e.locator.resource_id or "")
        for e in elements
        if e.attributes.get("package") == package
        and (e.clickable or e.editable or e.scrollable or e.checkable or e.long_clickable)
    )
    parts = sorted(f"{cls}#{rid}x{min(n, 3)}" for (cls, rid), n in counts.items())
    digest = hashlib.sha1("|".join([package, window, *parts]).encode("utf-8")).hexdigest()[:8]
    return f"s:{digest}"


def short_activity(package: str, activity: str) -> str:
    if activity.startswith(package + "."):
        return activity[len(package) :]
    return activity


def parse_current_focus(dumpsys_window: str) -> tuple[str, str] | None:
    """`dumpsys window` → (paket, activity); yedek ön plan tespiti."""
    matches = list(_FOCUS.finditer(dumpsys_window))
    if not matches:
        return None
    last = matches[-1]
    return last["pkg"], last["act"]


# ---------------------------------------------------------------- cihazdan okuma
U2_CALL_TIMEOUT_S = 30.0
APP_TIMEOUT_S = 25.0  # ön plan sorgusu: u2 kabuğu + `dumpsys window` yedeği (10 sn, bir yineleme)


def connect_u2(serial: str) -> Any:
    """uiautomator2 bağlantısı (K9: uiautomator2 yalnızca ui.py / input.py'de içe aktarılır)."""
    import uiautomator2  # ağır içe aktarma: yalnızca gerektiğinde

    device = uiautomator2.connect(serial)
    call = device.jsonrpc_call

    def bounded(method: str, params: Any = None, timeout: float = U2_CALL_TIMEOUT_S) -> Any:
        """Kütüphane yanıtı 300 sn bekler; cihazdaki sunucuyu ancak ondan sonra yeniden başlatıp yineler.
        Görüldü (API 34): bir dokunuş yanıtsız kaldı, cihaz testi kendi 60 sn sınırına takıldı."""
        return call(method, params, min(timeout, U2_CALL_TIMEOUT_S))

    device.jsonrpc_call = bounded
    return device


class U2Device(Protocol):
    def dump_hierarchy(
        self, compressed: bool = ..., pretty: bool = ..., max_depth: int | None = ...
    ) -> str: ...

    def app_current(self) -> dict[str, Any]: ...


@dataclass(frozen=True)
class RawScreen:
    xml: str
    package: str
    activity: str
    source: str  # "u2" | "u2_compressed" | "uiautomator_cli"


class UiReader:
    REMOTE_DUMP = "/sdcard/aegis_ui.xml"

    def __init__(
        self,
        device: U2Device,
        adb: AdbClient,
        dump_timeout_s: float = 10.0,
        fallback_cli: bool = True,
    ) -> None:
        self.device = device
        self.adb = adb
        self.dump_timeout_s = dump_timeout_s
        self.fallback_cli = fallback_cli
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aegis-ui")
        self._app_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aegis-app")
        self._usual_mismatch: set[str] = set()  # ağacında kendi paketi hiç görünmeyen ön plan uygulamaları

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._app_pool.shutdown(wait=False, cancel_futures=True)

    def _with_timeout(self, fn: Callable[[], str], what: str) -> str:
        """Watchdog: çağrı `dump_timeout_s`'yi aşarsa DriverTimeout (iş parçacığı arka planda kalır)."""
        future = self._pool.submit(fn)
        try:
            return future.result(timeout=self.dump_timeout_s)
        except FutureTimeout as exc:
            future.cancel()
            # Takılan iş havuzu tıkamasın: yeni havuz aç.
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aegis-ui")
            raise DriverTimeout(f"{what} {self.dump_timeout_s:.0f} sn içinde bitmedi") from exc

    def dump(self) -> tuple[str, str]:
        """(xml, kaynak). Sıra: u2 → u2 compressed → `uiautomator dump` CLI; hepsi olmazsa hata."""
        errors: list[str] = []
        for compressed in (False, True):
            try:
                xml = self._with_timeout(partial(self._dump_u2, compressed), "UI ağacı okuma")
                if xml.strip():
                    return xml, "u2_compressed" if compressed else "u2"
                errors.append("boş ağaç")
            except DriverTimeout as exc:
                errors.append(str(exc))
            except Exception as exc:  # uiautomator2 kendi istisna hiyerarşisini kullanır
                errors.append(f"{type(exc).__name__}: {exc}")
        if self.fallback_cli:
            try:
                return self.dump_cli(), "uiautomator_cli"
            except DriverError as exc:
                errors.append(str(exc))
        raise DriverError("UI ağacı okunamadı: " + "; ".join(errors))

    def _dump_u2(self, compressed: bool) -> str:
        return self.device.dump_hierarchy(compressed=compressed, pretty=False, max_depth=50)

    def dump_cli(self) -> str:
        self.adb.shell("uiautomator", "dump", self.REMOTE_DUMP, timeout_s=max(self.dump_timeout_s, 15))
        data = self.adb.exec_out("cat", self.REMOTE_DUMP, timeout_s=15)
        text = data.decode("utf-8", errors="replace")
        if "<hierarchy" not in text:
            raise DriverError("uiautomator dump geçerli XML üretmedi")
        return text

    def current_app(self) -> tuple[str, str]:
        """(paket, activity): `app_current()`; olmazsa `dumpsys window` yedeği."""
        try:
            info = self.device.app_current()
            package, activity = str(info.get("package") or ""), str(info.get("activity") or "")
            if package:
                return package, activity
        except Exception:
            pass
        out = self.adb.query("dumpsys", "window", "windows", check=False, timeout_s=10).stdout
        found = parse_current_focus(out)
        return found if found else ("", "")

    def read_raw(self) -> RawScreen:
        """Ön plan uygulaması ve ağaç. İkisi tutmuyorsa ekran geçişinde okunmuştur: bir kez yinelenir."""
        raw = self._read_once()
        if _agrees(raw):
            self._usual_mismatch.discard(raw.package)
        elif raw.package not in self._usual_mismatch:
            raw = self._read_once()
            if not _agrees(raw):
                self._usual_mismatch.add(raw.package)
        return raw

    def _read_once(self) -> RawScreen:
        """Ön plan sorgusu (`dumpsys`) ağaç okumayı beklemez: ikisi ayrı kanaldan, aynı anda yapılır."""
        app = self._app_pool.submit(self.current_app)
        xml, source = self.dump()
        try:
            package, activity = app.result(timeout=APP_TIMEOUT_S)
        except FutureTimeout as exc:
            self._app_pool.shutdown(wait=False, cancel_futures=True)
            self._app_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aegis-app")
            raise DriverTimeout(f"ön plan uygulaması {APP_TIMEOUT_S:.0f} sn içinde okunamadı") from exc
        return RawScreen(xml=xml, package=package, activity=activity, source=source)


def _agrees(raw: RawScreen) -> bool:
    return not raw.package or f'package="{raw.package}"' in raw.xml or "package=" not in raw.xml
