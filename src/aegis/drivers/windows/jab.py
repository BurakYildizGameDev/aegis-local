"""Java Access Bridge (JAB) istemcisi: Swing/AWT pencerelerinin erişilebilirlik ağacı (W9b, ADR 0048 §8).

Swing pencereleri UI Automation'a boş görünür; Java'nın ağacı ayrı bir DLL üzerinden okunur. Köprü yalnız
kullanılan Java çalışma zamanında `jdk.accessibility` modülü ve köprü DLL'leri varsa açılır
(`bridge_support`): modül yokken `assistive_technologies` ayarı AWT'yi başlarken çökertir.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import queue
import re
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import Future, TimeoutError
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from aegis.core.errors import DriverError, DriverTimeout
from aegis.core.models import Bounds, ElementType, Locator, UIElement
from aegis.drivers.locator import element_id_for
from aegis.drivers.windows import win32

JAB_CLIENT_DLL = "WindowsAccessBridge-64.dll"
# JDK 9+ adı. JDK 8'deki `JavaAccessBridge-64.dll` aranmaz: orada `release` dosyası modül listesi taşımaz.
JAB_SERVER_DLL = "javaaccessbridge.dll"
JAB_PROVIDER = "com.sun.java.accessibility.AccessBridge"
JAB_TOOL_OPTION = f"-Djavax.accessibility.assistive_technologies={JAB_PROVIDER}"
JAVA_TOOL_OPTIONS = "JAVA_TOOL_OPTIONS"
AWT_WINDOW_CLASSES = ("SunAwtFrame", "SunAwtDialog", "SunAwtWindow")
JOBJECT64 = ctypes.c_int64
WARMUP_S = 1.0  # Windows_run sonrası JVM'lerin köprüyü bulması için mesaj boşaltma süresi
MAX_CHILDREN = 500  # düğüm başına okunan çocuk (büyük tablo ve listeler süreyi tüketmesin)
_PM_REMOVE = 1


def java_home_of(pids: Iterable[int]) -> Path | None:
    """Hedefin yüklediği `jvm.dll`'den Java dizini; bulunamazsa `java.exe`/`javaw.exe` görüntüsünden.

    Önce DLL'e bakılır: PATH'teki `java.exe` yalnızca bir yönlendirici olabilir (Oracle `javapath`).
    """
    fallback: Path | None = None
    for pid in pids:
        try:
            process = psutil.Process(pid)
            if fallback is None and process.name().casefold() in {"java.exe", "javaw.exe"}:
                fallback = Path(process.exe()).parent.parent
            for mapping in process.memory_maps():
                path = mapping.path.lower().replace("/", "\\")
                if path.endswith(("\\bin\\server\\jvm.dll", "\\bin\\client\\jvm.dll")):
                    return Path(mapping.path).parent.parent.parent
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    return fallback


def bridge_support(home: Path) -> str | None:
    """Köprü bu çalışma zamanında güvenle açılabiliyorsa None, değilse neden kodu."""
    release = home / "release"
    if not release.is_file():
        return "no_release"
    match = re.search(r'^MODULES="([^"]*)"', release.read_text(encoding="utf-8", errors="replace"), re.M)
    if not match or "jdk.accessibility" not in match.group(1).split():
        return "no_jdk_accessibility"
    if not (home / "bin" / JAB_CLIENT_DLL).is_file() or not (home / "bin" / JAB_SERVER_DLL).is_file():
        return "no_bridge_dll"
    return None


def java_version(home: Path) -> str:
    try:
        text = (home / "release").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    match = re.search(r'^JAVA_VERSION="([^"]*)"', text, re.M)
    return match.group(1) if match else ""


def is_awt_window(class_name: str) -> bool:
    return class_name.startswith(AWT_WINDOW_CLASSES)


@dataclass(frozen=True)
class JabNode:
    role: str
    name: str
    description: str
    states: frozenset[str]
    rect: tuple[int, int, int, int]
    path: str
    has_action: bool


_BUTTON = {"push button", "menu", "menu item", "page tab", "combo box", "hyperlink"}
_CHECK = {"check box", "radio button", "check box menu item", "radio button menu item"}
_CONTAINER = {
    "panel",
    "root pane",
    "layered pane",
    "viewport",
    "scroll pane",
    "frame",
    "dialog",
    "internal frame",
    "menu bar",
    "tool bar",
    "split pane",
    "filler",
    "glass pane",
    "option pane",
}


def to_elements(nodes: Sequence[JabNode]) -> tuple[UIElement, ...]:
    result: list[UIElement] = []
    for node in nodes:
        role, states = node.role.lower(), node.states
        if role == "scroll bar":
            continue
        editable = role in {"text", "password text"} and "editable" in states
        if role in _BUTTON:
            kind, clickable, checkable, password = ElementType.BUTTON, True, False, False
        elif role == "toggle button":
            kind, clickable, checkable, password = ElementType.SWITCH, True, True, False
        elif role in _CHECK:
            kind, clickable, checkable, password = ElementType.CHECKBOX, True, True, False
        elif role in {"text", "password text"}:
            kind, clickable, checkable, password = ElementType.INPUT, False, False, role == "password text"
        elif role in {"list", "table", "tree"}:
            kind, clickable, checkable, password = ElementType.LIST, False, False, False
        elif role in {"label", "list item", "tree node"}:
            kind, clickable, checkable, password = (
                ElementType.TEXT,
                node.has_action or "selectable" in states,
                False,
                False,
            )
        elif role == "icon":
            kind, clickable, checkable, password = ElementType.IMAGE, False, False, False
        elif role in _CONTAINER:
            kind, clickable, checkable, password = ElementType.CONTAINER, False, False, False
        else:
            kind, clickable, checkable, password = ElementType.UNKNOWN, node.has_action, False, False
        x1, y1, x2, y2 = node.rect
        bounds = Bounds(x1=x1, y1=y1, x2=x2, y2=y2)
        name = node.name[:1000]
        locator = Locator(
            resource_id=None,
            content_desc=name or None,
            text=name or None,
            class_name=f"jab:{role}",
            structural_path=node.path,
            bounds=bounds,
        )
        result.append(
            UIElement(
                element_id=element_id_for(locator),
                element_type=kind,
                text=name,
                hint=node.description,
                content_desc=name,
                bounds=bounds,
                clickable=clickable,
                editable=editable,
                checkable=checkable,
                checked="checked" in states,
                enabled="enabled" in states,
                focused="focused" in states,
                password=password,
                locator=locator,
                attributes={"jab": True, "role": role, "states": sorted(states)},
            )
        )
    return tuple(result)


class _ContextInfo(ctypes.Structure):
    """`AccessibleContextInfo` (AccessBridgePackages.h)."""

    _fields_ = [
        ("name", ctypes.c_wchar * 1024),
        ("description", ctypes.c_wchar * 1024),
        ("role", ctypes.c_wchar * 256),
        ("role_en_US", ctypes.c_wchar * 256),
        ("states", ctypes.c_wchar * 256),
        ("states_en_US", ctypes.c_wchar * 256),
        ("indexInParent", ctypes.c_int),
        ("childrenCount", ctypes.c_int),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("accessibleComponent", ctypes.c_int),
        ("accessibleAction", ctypes.c_int),
        ("accessibleSelection", ctypes.c_int),
        ("accessibleText", ctypes.c_int),
        ("accessibleInterfaces", ctypes.c_int),
    ]


def _bind(dll: Any) -> None:
    """Dışa aktarımların imzaları. Nesne tutamaçları 64 bittir; varsayılan `c_int` dönüşü onları keser."""
    vm, obj = ctypes.c_long, JOBJECT64
    signatures: tuple[tuple[str, list[Any], Any], ...] = (
        ("Windows_run", [], None),
        ("isJavaWindow", [wintypes.HWND], ctypes.c_int),
        (
            "getAccessibleContextFromHWND",
            [wintypes.HWND, ctypes.POINTER(vm), ctypes.POINTER(obj)],
            ctypes.c_int,
        ),
        ("getAccessibleContextInfo", [vm, obj, ctypes.POINTER(_ContextInfo)], ctypes.c_int),
        ("getAccessibleChildFromContext", [vm, obj, ctypes.c_int], obj),
        ("releaseJavaObject", [vm, obj], None),
    )
    for name, argtypes, restype in signatures:
        function = getattr(dll, name)
        function.argtypes = argtypes
        function.restype = restype


def read_nodes(
    dll: Any, hwnd: int, *, max_depth: int, max_elements: int, deadline: float, now: Callable[[], float]
) -> list[JabNode]:
    """Pencerenin görünen düğümleri, derinlik öncelikli. Alınan her nesne, atlansa da serbest bırakılır."""
    vm, root = ctypes.c_long(), JOBJECT64()
    if not dll.isJavaWindow(hwnd):
        return []
    if not dll.getAccessibleContextFromHWND(hwnd, ctypes.byref(vm), ctypes.byref(root)):
        return []
    results: list[JabNode] = []

    def visit(context: int, path: str, depth: int) -> None:
        info = _ContextInfo()
        if not dll.getAccessibleContextInfo(vm.value, context, ctypes.byref(info)):
            return
        states = frozenset(part.strip().lower() for part in info.states_en_US.split(",") if part.strip())
        if "showing" not in states or info.width <= 0 or info.height <= 0:
            return
        results.append(
            JabNode(
                role=info.role_en_US.strip().lower(),
                name=info.name,
                description=info.description,
                states=states,
                rect=(info.x, info.y, info.x + info.width, info.y + info.height),
                path=path,
                has_action=bool(info.accessibleAction),
            )
        )
        if depth >= max_depth:
            return
        for index in range(min(info.childrenCount, MAX_CHILDREN)):
            if len(results) >= max_elements or now() >= deadline:
                return
            child = dll.getAccessibleChildFromContext(vm.value, context, index)
            if not child:
                continue
            try:
                visit(child, f"{path}/{index}" if path else str(index), depth + 1)
            finally:
                dll.releaseJavaObject(vm.value, child)

    try:
        visit(root.value, "", 0)
    finally:
        dll.releaseJavaObject(vm.value, root.value)
    return results


class JabClient:
    """JAB DLL çağrılarını mesaj pompalayan tek bir iş parçacığında çalıştırır (DLL'in koşulu)."""

    def __init__(self, dll: Path):
        if not win32.IS_WINDOWS:
            raise DriverError("Java Access Bridge yalnızca Windows'ta kullanılabilir")
        self._path = dll
        self._jobs: queue.Queue[tuple[Future[Any], Callable[[Any], Any]] | None] = queue.Queue()
        self._ready: Future[None] = Future()
        self._thread = threading.Thread(target=self._run, name="aegis-jab", daemon=True)

    @classmethod
    def start(cls, dll: Path) -> JabClient:
        client = cls(dll)
        client._thread.start()
        try:
            client._ready.result(5 + WARMUP_S)
        except Exception as exc:
            client._jobs.put(None)
            raise DriverError(f"Java Access Bridge başlatılamadı: {exc}") from exc
        return client

    def _run(self) -> None:
        try:
            dll: Any = ctypes.CDLL(str(self._path))
            user32: Any = ctypes.CDLL("user32")
            message = ctypes.POINTER(wintypes.MSG)
            user32.PeekMessageW.argtypes = [
                message,
                wintypes.HWND,
                wintypes.UINT,
                wintypes.UINT,
                wintypes.UINT,
            ]
            user32.TranslateMessage.argtypes = [message]
            user32.DispatchMessageW.argtypes = [message]
            user32.DispatchMessageW.restype = ctypes.c_ssize_t
            _bind(dll)
            dll.Windows_run()
            warm_until = time.monotonic() + WARMUP_S
            while time.monotonic() < warm_until:
                _pump(user32)
                time.sleep(0.01)
        except BaseException as exc:
            self._ready.set_exception(exc)
            return
        self._ready.set_result(None)
        while True:
            _pump(user32)
            try:
                job = self._jobs.get(timeout=0.01)
            except queue.Empty:
                continue
            if job is None:
                break
            future, call = job
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(call(dll))
            except BaseException as exc:
                future.set_exception(exc)
        # DLL dosyası çalışma klasöründeki kopyadır; bırakılmazsa klasör silinemez.
        kernel32: Any = ctypes.CDLL("kernel32")
        kernel32.FreeLibrary.argtypes = [wintypes.HMODULE]
        kernel32.FreeLibrary(dll._handle)

    def _call(self, call: Callable[[Any], Any], timeout_s: float) -> Any:
        future: Future[Any] = Future()
        self._jobs.put((future, call))
        try:
            return future.result(timeout_s)
        except TimeoutError as exc:
            future.cancel()
            raise DriverTimeout("Java Access Bridge zaman aşımına uğradı") from exc

    def is_java_window(self, hwnd: int) -> bool:
        return bool(self._call(lambda dll: dll.isJavaWindow(hwnd), 3))

    def read_window(self, hwnd: int, *, max_depth: int, max_elements: int, timeout_s: float) -> list[JabNode]:
        deadline = time.monotonic() + timeout_s
        nodes: list[JabNode] = self._call(
            lambda dll: read_nodes(
                dll,
                hwnd,
                max_depth=max_depth,
                max_elements=max_elements,
                deadline=deadline,
                now=time.monotonic,
            ),
            timeout_s + 1,
        )
        return nodes

    def close(self) -> None:
        self._jobs.put(None)
        self._thread.join(2)


def _pump(user32: Any) -> None:
    msg = wintypes.MSG()
    while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, _PM_REMOVE):
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
