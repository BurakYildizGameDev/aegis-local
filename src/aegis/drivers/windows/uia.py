"""Zaman aşımı sınırlı, tek MTA iş parçacıklı UI Automation istemcisi."""

from __future__ import annotations

import queue
import sys
import threading
import time
from collections.abc import Callable
from typing import Any, cast

from aegis.core.errors import DriverError, DriverTimeout
from aegis.drivers.windows.types import RawNode, RawTree
from aegis.drivers.windows.win32 import IS_WINDOWS, require_windows

_UNAVAILABLE = 0x80040201
_TIMEOUT = 0x80131505
_WIN32_TIMEOUT = 0x800705B4
_RPC_E_CHANGED_MODE = 0x80010106
_INVALID_HWND = 0x80070578
_UNEXPECTED = 0x8000FFFF


class WindowGone(DriverError):
    """Okunan pencere ya da öğe artık yok (kapandı). Kalıcı UIA arızasından ayrı tutulur: sürücü yalnızca bunu
    yeniden dener."""


class UiaCallFailed(DriverError):
    """Hedef uygulamanın UIA sağlayıcısı çağrıyı hatayla döndürdü (ör. Flutter'da `SetValue` → E_FAIL)."""


class UiaClient:
    """UIA çağrılarını ana iş parçacığından yalıtan istemci."""

    def __init__(self, read_timeout_ms: int) -> None:
        if read_timeout_ms <= 0:
            raise ValueError("read_timeout_ms pozitif olmalı")
        self.read_timeout_ms = read_timeout_ms
        self._queue: queue.Queue[tuple[Callable[[], Any], threading.Event, list[Any]] | None] = queue.Queue()
        self._state_lock = threading.Lock()
        self._active = False
        self._closed = False
        self._conn: tuple[Any, Any, Any] | None = None
        self._thread = threading.Thread(target=self._worker, daemon=True, name="aegis-uia")
        self._thread.start()

    def _worker(self) -> None:
        comtypes_mod: Any = None
        co_initialized = False
        if IS_WINDOWS:
            if not hasattr(sys, "coinit_flags"):
                setattr(sys, "coinit_flags", 0)  # noqa: B010 — COINIT_MULTITHREADED
            try:
                import comtypes as _comtypes

                comtypes_mod = _comtypes
                try:
                    comtypes_mod.CoInitializeEx(comtypes_mod.COINIT_MULTITHREADED)
                    co_initialized = True
                except OSError as exc:
                    raw_code = getattr(exc, "winerror", None)
                    if raw_code is None:
                        raw_code = getattr(exc, "hresult", 0)
                    code = int(raw_code or 0) & 0xFFFFFFFF
                    if code != _RPC_E_CHANGED_MODE:
                        raise
            except ImportError:
                comtypes_mod = None
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    return
                fn, done, result = item
                try:
                    result.append(fn())
                except BaseException as exc:
                    result.append(exc)
                finally:
                    done.set()
                    with self._state_lock:
                        self._active = False
        finally:
            self._conn = None
            if co_initialized and comtypes_mod is not None:
                comtypes_mod.CoUninitialize()

    def _call(self, fn: Callable[[], Any]) -> Any:
        if self._closed:
            raise DriverError("UIA istemcisi kapatılmış")
        with self._state_lock:
            if self._active:
                raise DriverTimeout("UIA meşgul")
            self._active = True
        event = threading.Event()
        result: list[Any] = []
        self._queue.put((fn, event, result))
        try:
            if not event.wait(self.read_timeout_ms / 1000 + 1.0):
                raise DriverTimeout("UIA çağrısı zaman aşımına uğradı")
            value = result[0]
            if isinstance(value, BaseException):
                raise _convert_error(value)
            return value
        finally:
            if event.is_set():
                with self._state_lock:
                    self._active = False

    def _connect(self) -> tuple[Any, Any, Any]:
        require_windows("UI Automation yalnızca Windows'ta")
        if self._conn is not None:
            return self._conn
        if not hasattr(sys, "coinit_flags"):
            setattr(sys, "coinit_flags", 0)  # noqa: B010 — COINIT_MULTITHREADED; comtypes içe aktarılırken okur
        import comtypes.client

        module = comtypes.client.GetModule("UIAutomationCore.dll")
        cls = getattr(module, "CUIAutomation8", None) or module.CUIAutomation
        automation = comtypes.client.CreateObject(cls, interface=module.IUIAutomation)
        try:
            automation2 = automation.QueryInterface(module.IUIAutomation2)
            automation2.ConnectionTimeout = self.read_timeout_ms
            automation2.TransactionTimeout = self.read_timeout_ms
        except Exception:
            automation2 = automation
        cache = automation.CreateCacheRequest()
        props = (
            "UIA_ControlTypePropertyId",
            "UIA_AutomationIdPropertyId",
            "UIA_NamePropertyId",
            "UIA_ClassNamePropertyId",
            "UIA_FrameworkIdPropertyId",
            "UIA_HelpTextPropertyId",
            "UIA_BoundingRectanglePropertyId",
            "UIA_IsEnabledPropertyId",
            "UIA_IsOffscreenPropertyId",
            "UIA_HasKeyboardFocusPropertyId",
            "UIA_IsPasswordPropertyId",
            "UIA_ProcessIdPropertyId",
            "UIA_NativeWindowHandlePropertyId",
            "UIA_IsInvokePatternAvailablePropertyId",
            "UIA_IsValuePatternAvailablePropertyId",
            "UIA_IsTogglePatternAvailablePropertyId",
            "UIA_IsSelectionItemPatternAvailablePropertyId",
            "UIA_IsExpandCollapsePatternAvailablePropertyId",
            "UIA_IsScrollPatternAvailablePropertyId",
            "UIA_ValueValuePropertyId",
            "UIA_ValueIsReadOnlyPropertyId",
            "UIA_ToggleToggleStatePropertyId",
            "UIA_SelectionItemIsSelectedPropertyId",
            "UIA_ScrollHorizontallyScrollablePropertyId",
            "UIA_ScrollVerticallyScrollablePropertyId",
        )
        for prop in props:
            cache.AddProperty(getattr(module, prop))
        cache.TreeScope = module.TreeScope_Subtree
        # Bağlantı yalnızca UIA iş parçacığında kurulur ve orada yeniden kullanılır.
        self._conn = (automation, module, cache)
        return self._conn

    def read_window(self, hwnd: int, *, max_depth: int, max_elements: int) -> RawTree:
        if max_depth < 0 or max_elements < 1:
            raise ValueError("Ağaç sınırları geçersiz")
        return cast(RawTree, self._call(lambda: self._read_window(hwnd, max_depth, max_elements)))

    def _read_window(self, hwnd: int, max_depth: int, max_elements: int) -> RawTree:
        started = time.monotonic()
        automation, module, cache = self._connect()
        try:
            root = automation.ElementFromHandle(hwnd)
            count = [0]
            skipped = [0]
            try:
                cached = root.BuildUpdatedCache(cache)
                node, reason, _ = _from_cache(cached, 0, max_depth, max_elements, count, module, skipped)
                nodes_read = count[0]
            except Exception as exc:
                if _hresult(exc) in (_UNAVAILABLE, _INVALID_HWND, _UNEXPECTED):
                    raise WindowGone("Pencere artık kullanılabilir değil") from exc
                if not _is_timeout(exc):
                    raise
                node, reason, nodes_read = self._breadth(
                    root, cache, module, max_depth, max_elements, started
                )
            return RawTree(
                node,
                reason,
                (time.monotonic() - started) * 1000,
                nodes_read=nodes_read,
                skipped_children=skipped[0],
            )
        except Exception as exc:
            if isinstance(exc, DriverError):
                raise
            if _hresult(exc) in (_UNAVAILABLE, _INVALID_HWND, _UNEXPECTED):
                raise WindowGone("Pencere okunurken kapandı") from exc
            raise _convert_error(exc) from exc

    def _breadth(
        self, root: Any, cache: Any, module: Any, max_depth: int, max_elements: int, started: float
    ) -> tuple[RawNode, str | None, int]:
        entries: list[tuple[Any, int, list[int]]] = [(root, 0, [])]
        pending = [0]
        count = 1
        reason: str | None = None
        while pending:
            if (time.monotonic() - started) * 1000 >= self.read_timeout_ms:
                reason = "timeout"
                break
            parent_index = pending.pop(0)
            element, depth, child_indexes = entries[parent_index]
            if depth >= max_depth:
                reason = "max_depth"
                break
            try:
                found = element.FindAllBuildCache(
                    module.TreeScope_Children, automation_condition(element, module), cache
                )
                for i in range(found.Length):
                    if count >= max_elements:
                        reason = "max_elements"
                        break
                    child = found.GetElement(i)
                    child_index = len(entries)
                    entries.append((child, depth + 1, []))
                    child_indexes.append(child_index)
                    pending.append(child_index)
                    count += 1
                if reason is not None:
                    break
            except Exception as exc:
                if _is_timeout(exc):
                    reason = "timeout"
                    break
                raise
            if depth + 1 >= max_depth and pending:
                reason = "max_depth"
                break

        def build(index: int) -> RawNode:
            element, _, child_ids = entries[index]
            children = [build(child_id) for child_id in child_ids]
            return _make_node(element, children, module, value_cached=index != 0)

        return build(0), reason, len(entries)

    def element_at(self, x: int, y: int) -> RawNode | None:
        return cast(RawNode | None, self._call(lambda: self._element_at(x, y)))

    def _element_at(self, x: int, y: int) -> RawNode | None:
        automation, module, _cache = self._connect()
        try:
            element = automation.ElementFromPoint(_point(module, x, y))
            return _make_node(element, [], module, value_cached=False)
        except Exception as exc:
            if _hresult(exc) == _UNAVAILABLE:
                return None
            raise _convert_error(exc) from exc

    def set_value(self, x: int, y: int, text: str, allowed_pids: frozenset[int]) -> str | None:
        return cast(str | None, self._call(lambda: self._set_value(x, y, text, allowed_pids)))

    def _set_value(self, x: int, y: int, text: str, allowed_pids: frozenset[int]) -> str | None:
        automation, module, _ = self._connect()
        try:
            element = automation.ElementFromPoint(_point(module, x, y))
            pid = int(element.CurrentProcessId)
            if pid not in allowed_pids:
                raise DriverError("UIA öğesi hedef sürece ait değil")
            if not element.GetCurrentPropertyValue(module.UIA_IsValuePatternAvailablePropertyId):
                return None
            if element.GetCurrentPropertyValue(module.UIA_ValueIsReadOnlyPropertyId):
                return None
            pattern = element.GetCurrentPattern(module.UIA_ValuePatternId).QueryInterface(
                module.IUIAutomationValuePattern
            )
            pattern.SetValue(text)
            return str(pattern.CurrentValue)
        except Exception as exc:
            if isinstance(exc, DriverError):
                raise
            raise _convert_error(exc) from exc

    def close(self) -> None:
        self._closed = True
        if self._thread.is_alive():
            self._queue.put(None)


def automation_condition(element: Any, module: Any) -> Any:
    del element
    return module.TrueCondition


def _from_cache(
    element: Any,
    depth: int,
    max_depth: int,
    max_elements: int,
    count: list[int],
    module: Any,
    skipped: list[int] | None = None,
) -> tuple[RawNode, str | None, bool]:
    count[0] += 1
    children: list[RawNode] = []
    partial: str | None = None
    if depth < max_depth and count[0] < max_elements:
        try:
            collection = element.GetCachedChildren()
            for index in range(collection.Length):
                if count[0] >= max_elements:
                    partial = "max_elements"
                    break
                try:
                    child, child_reason, _ = _from_cache(
                        collection.GetElement(index),
                        depth + 1,
                        max_depth,
                        max_elements,
                        count,
                        module,
                        skipped,
                    )
                except Exception:
                    if skipped is not None:
                        skipped[0] += 1
                    continue  # tek bir öğenin okunamaması kardeşlerini silmesin
                children.append(child)
                partial = partial or child_reason
        except Exception:
            pass
    elif depth >= max_depth:
        try:
            if element.GetCachedChildren().Length:
                partial = "max_depth"
        except Exception:
            pass
    elif count[0] >= max_elements:
        try:
            if element.GetCachedChildren().Length:
                partial = "max_elements"
        except Exception:
            pass
    return _make_node(element, children, module, value_cached=True), partial, True


def _make_node(element: Any, children: list[RawNode], module: Any, value_cached: bool) -> RawNode:
    def prop(name: str, default: Any = None) -> Any:
        try:
            if value_cached:
                return element.GetCachedPropertyValue(getattr(module, name))
            return element.GetCurrentPropertyValue(getattr(module, name))
        except Exception:
            return default

    pattern_names = (
        ("invoke", "Invoke"),
        ("value", "Value"),
        ("toggle", "Toggle"),
        ("selection_item", "SelectionItem"),
        ("expand_collapse", "ExpandCollapse"),
        ("scroll", "Scroll"),
    )
    patterns = frozenset(
        name for name, key in pattern_names if prop(f"UIA_Is{key}PatternAvailablePropertyId", False)
    )
    rect = prop("UIA_BoundingRectanglePropertyId", (0, 0, 0, 0))
    bounds = rect_from_uia(rect)
    password = bool(prop("UIA_IsPasswordPropertyId", False))
    value = None if password else prop("UIA_ValueValuePropertyId")
    return RawNode(
        control_type=int(prop("UIA_ControlTypePropertyId", 0)),
        automation_id=str(prop("UIA_AutomationIdPropertyId", "") or ""),
        name=str(prop("UIA_NamePropertyId", "") or ""),
        class_name=str(prop("UIA_ClassNamePropertyId", "") or ""),
        framework_id=str(prop("UIA_FrameworkIdPropertyId", "") or ""),
        help_text=str(prop("UIA_HelpTextPropertyId", "") or ""),
        rect=bounds,
        enabled=bool(prop("UIA_IsEnabledPropertyId", True)),
        offscreen=bool(prop("UIA_IsOffscreenPropertyId", False)),
        focused=bool(prop("UIA_HasKeyboardFocusPropertyId", False)),
        password=password,
        pid=int(prop("UIA_ProcessIdPropertyId", 0) or 0),
        hwnd=int(prop("UIA_NativeWindowHandlePropertyId", 0) or 0),
        patterns=patterns,
        value=str(value) if value is not None else None,
        value_readonly=bool(prop("UIA_ValueIsReadOnlyPropertyId", True)),
        toggle_state=int(prop("UIA_ToggleToggleStatePropertyId", 0) or 0) if "toggle" in patterns else None,
        selected=(
            bool(prop("UIA_SelectionItemIsSelectedPropertyId")) if "selection_item" in patterns else None
        ),
        scroll_h=bool(prop("UIA_ScrollHorizontallyScrollablePropertyId", False)),
        scroll_v=bool(prop("UIA_ScrollVerticallyScrollablePropertyId", False)),
        children=tuple(children),
    )


def _point(module: Any, x: int, y: int) -> Any:
    """ElementFromPoint bir POINT yapısı ister (tuple kabul etmez)."""
    point_type = getattr(module, "tagPOINT", None)
    if point_type is None:
        from ctypes import wintypes

        point_type = wintypes.POINT
    return point_type(x, y)


def rect_from_uia(value: Any) -> tuple[int, int, int, int]:
    """UIA BoundingRectangle özelliği (sol, üst, genişlik, yükseklik) dizisidir → (x1, y1, x2, y2)."""
    try:
        left, top, width, height = (round(float(v)) for v in value)
    except (TypeError, ValueError):
        return (0, 0, 0, 0)
    return (left, top, left + width, top + height)


def _hresult(exc: BaseException) -> int:
    return int(getattr(exc, "hresult", 0)) & 0xFFFFFFFF


def _is_timeout(exc: BaseException) -> bool:
    code = _hresult(exc)
    # UIA_E_TIMEOUT, HRESULT_FROM_WIN32(ERROR_TIMEOUT) = 0x800705B4 ve RPC_E_* (donmuş hedef uygulama)
    return code in (_TIMEOUT, _WIN32_TIMEOUT) or (code & 0xFFFF0000) == 0x80010000


def _convert_error(exc: BaseException) -> DriverError:
    if isinstance(exc, DriverError):
        return exc
    if _is_timeout(exc):
        return DriverTimeout("UIA çağrısı zaman aşımına uğradı")
    if _hresult(exc) in (_UNAVAILABLE, _INVALID_HWND):
        return WindowGone("UIA öğesi artık kullanılabilir değil")
    return UiaCallFailed(f"UIA hatası: {exc}")
