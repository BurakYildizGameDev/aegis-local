"""UiaClient iş parçacığı, zaman aşımı, hata çevirisi ve önbellek dönüştürme testleri."""

from __future__ import annotations

import sys
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from aegis.core.errors import DriverError, DriverTimeout
from aegis.drivers.windows import uia as uia_mod
from aegis.drivers.windows.uia import (
    UiaClient,
    WindowGone,
    _convert_error,
    _from_cache,
    _hresult,
    _is_timeout,
    _make_node,
    automation_condition,
)


class ComError(Exception):
    def __init__(self, message: str, hresult: int) -> None:
        super().__init__(message)
        self.hresult = hresult


def _fake_module() -> SimpleNamespace:
    prop_names = (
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
    attrs: dict[str, Any] = {name: name for name in prop_names}
    attrs.update(
        {
            "TreeScope_Children": 2,
            "TrueCondition": "TRUE_COND",
            "UIA_ValuePatternId": 10002,
            "IUIAutomationValuePattern": object,
        }
    )
    return SimpleNamespace(**attrs)


class FakeCollection:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    @property
    def Length(self) -> int:
        return len(self._items)

    def GetElement(self, index: int) -> Any:
        return self._items[index]


class FakeElement:
    def __init__(
        self,
        props: dict[str, Any] | None = None,
        children: list[FakeElement] | None = None,
        *,
        pid: int = 11,
        pattern: Any = None,
    ) -> None:
        self.props = dict(props or {})
        self.children = list(children or [])
        self.CurrentProcessId = pid
        self._pattern = pattern
        self.cached_reads = 0
        self.current_reads = 0

    def _read_prop(self, prop_id: str) -> Any:
        if prop_id in self.props:
            val = self.props[prop_id]
            if isinstance(val, Exception):
                raise val
            return val
        raise KeyError(prop_id)

    def GetCachedPropertyValue(self, prop_id: str) -> Any:
        self.cached_reads += 1
        return self._read_prop(prop_id)

    def GetCurrentPropertyValue(self, prop_id: str) -> Any:
        self.current_reads += 1
        return self._read_prop(prop_id)

    def GetCachedChildren(self) -> FakeCollection:
        return FakeCollection(self.children)

    def GetCurrentPattern(self, pattern_id: int) -> Any:
        del pattern_id
        return self._pattern


def test_init_and_read_window_parameter_validation() -> None:
    with pytest.raises(ValueError, match="pozitif"):
        UiaClient(0)
    with pytest.raises(ValueError, match="pozitif"):
        UiaClient(-5)

    client = UiaClient(100)
    try:
        with pytest.raises(ValueError, match="sınırları"):
            client.read_window(1, max_depth=-1, max_elements=10)
        with pytest.raises(ValueError, match="sınırları"):
            client.read_window(1, max_depth=1, max_elements=0)
    finally:
        client.close()


def test_call_busy_timeout_reusable_and_closed() -> None:
    client = UiaClient(100)
    try:
        started = threading.Event()
        release = threading.Event()
        results: list[Any] = []

        def blocking_job() -> str:
            started.set()
            release.wait(timeout=2.0)
            return "bitti"

        t = threading.Thread(target=lambda: results.append(client._call(blocking_job)))
        t.start()
        assert started.wait(timeout=1.0)

        # İş parçacığı meşgulken ikinci çağrı DriverTimeout fırlatır.
        with pytest.raises(DriverTimeout, match="meşgul"):
            client._call(lambda: "ikinci")

        release.set()
        t.join(timeout=2.0)
        assert results == ["bitti"]
        assert client._call(lambda: 42) == 42

        # Zaman aşımı sonrası DriverTimeout, iş bitince yine kullanılabilir.
        client.read_timeout_ms = -950  # 0.05 sn bekleme
        started2 = threading.Event()
        release2 = threading.Event()

        def slow_job() -> str:
            started2.set()
            release2.wait(timeout=2.0)
            return "gec"

        with pytest.raises(DriverTimeout, match="zaman aşımı"):
            client._call(slow_job)
        assert started2.wait(timeout=1.0)
        release2.set()
        deadline = time.monotonic() + 1.0
        while client._active and time.monotonic() < deadline:
            time.sleep(0.005)
        client.read_timeout_ms = 200
        assert client._call(lambda: "yeniden") == "yeniden"
    finally:
        client.close()

    with pytest.raises(DriverError, match="kapatılmış"):
        client._call(lambda: 1)


def test_call_converts_worker_exceptions_and_stays_reusable() -> None:
    client = UiaClient(200)
    try:
        with pytest.raises(DriverTimeout, match="zaman aşımı"):
            client._call(lambda: (_ for _ in ()).throw(ComError("t", -2146233083)))
        with pytest.raises(DriverError, match="kullanılabilir değil"):
            client._call(lambda: (_ for _ in ()).throw(ComError("u", -2147220991)))
        assert client._call(lambda: "ok") == "ok"
    finally:
        client.close()


def test_hresult_and_error_translation() -> None:
    assert _hresult(RuntimeError("yok")) == 0
    assert _hresult(ComError("t", -2146233083)) == 0x80131505
    assert _hresult(ComError("u", -2147220991)) == 0x80040201

    assert _is_timeout(ComError("t", -2146233083)) is True
    assert _is_timeout(ComError("rpc", -2147417856)) is True  # 0x80010100
    assert _is_timeout(ComError("u", -2147220991)) is False
    assert _is_timeout(RuntimeError("x")) is False

    assert isinstance(_convert_error(ComError("t", -2146233083)), DriverTimeout)
    unavail = _convert_error(ComError("u", -2147220991))
    assert isinstance(unavail, DriverError)
    assert not isinstance(unavail, DriverTimeout)
    assert "kullanılabilir değil" in str(unavail)
    other = _convert_error(RuntimeError("genel"))
    assert isinstance(other, DriverError)
    assert not isinstance(other, DriverTimeout)
    assert "UIA hatası" in str(other)


def test_make_node_patterns_password_and_cached_vs_current() -> None:
    mod = _fake_module()
    el = FakeElement(
        {
            "UIA_ControlTypePropertyId": 50004,
            "UIA_AutomationIdPropertyId": "txtUser",
            "UIA_NamePropertyId": "Kullanıcı",
            "UIA_ClassNamePropertyId": "Edit",
            "UIA_FrameworkIdPropertyId": "WPF",
            "UIA_HelpTextPropertyId": "Adınız",
            "UIA_BoundingRectanglePropertyId": (10.4, 20.6, 100.2, 50.8),
            "UIA_IsEnabledPropertyId": True,
            "UIA_IsOffscreenPropertyId": False,
            "UIA_HasKeyboardFocusPropertyId": True,
            "UIA_IsPasswordPropertyId": False,
            "UIA_ProcessIdPropertyId": 77,
            "UIA_NativeWindowHandlePropertyId": 88,
            "UIA_IsInvokePatternAvailablePropertyId": True,
            "UIA_IsValuePatternAvailablePropertyId": True,
            "UIA_IsTogglePatternAvailablePropertyId": True,
            "UIA_IsSelectionItemPatternAvailablePropertyId": True,
            "UIA_IsExpandCollapsePatternAvailablePropertyId": True,
            "UIA_IsScrollPatternAvailablePropertyId": True,
            "UIA_ValueValuePropertyId": "ali",
            "UIA_ValueIsReadOnlyPropertyId": False,
            "UIA_ToggleToggleStatePropertyId": 1,
            "UIA_SelectionItemIsSelectedPropertyId": True,
            "UIA_ScrollHorizontallyScrollablePropertyId": True,
            "UIA_ScrollVerticallyScrollablePropertyId": False,
        }
    )
    node = _make_node(el, [], mod, value_cached=True)
    assert el.cached_reads > 0
    assert el.current_reads == 0
    assert node.patterns == frozenset(
        {"invoke", "value", "toggle", "selection_item", "expand_collapse", "scroll"}
    )
    assert node.rect == (10, 21, 110, 72)  # UIA: sol, üst, genişlik, yükseklik
    assert node.value == "ali"
    assert node.value_readonly is False
    assert node.toggle_state == 1
    assert node.selected is True
    assert (node.scroll_h, node.scroll_v) == (True, False)

    # Parola alanında value her zaman None olur; value_cached=False current okur.
    pwd_el = FakeElement(
        {
            "UIA_ControlTypePropertyId": 50004,
            "UIA_IsPasswordPropertyId": True,
            "UIA_ValueValuePropertyId": "gizli-123",
            "UIA_BoundingRectanglePropertyId": ValueError("bozuk rect"),
        }
    )
    pwd_node = _make_node(pwd_el, [], mod, value_cached=False)
    assert pwd_el.current_reads > 0
    assert pwd_node.password is True
    assert pwd_node.value is None
    assert pwd_node.rect == (0, 0, 0, 0)
    assert pwd_node.toggle_state is None
    assert pwd_node.selected is None


def test_from_cache_depth_and_element_limits() -> None:
    mod = _fake_module()
    leaf = FakeElement({"UIA_ControlTypePropertyId": 50000, "UIA_NamePropertyId": "Yaprak"})
    mid = FakeElement({"UIA_ControlTypePropertyId": 50033, "UIA_NamePropertyId": "Orta"}, [leaf])
    sib = FakeElement({"UIA_ControlTypePropertyId": 50000, "UIA_NamePropertyId": "Kardeş"})
    root = FakeElement({"UIA_ControlTypePropertyId": 50032, "UIA_NamePropertyId": "Kök"}, [mid, sib])

    full, reason_full, _ = _from_cache(root, 0, max_depth=5, max_elements=10, count=[0], module=mod)
    assert reason_full is None
    assert len(full.children) == 2
    assert full.children[0].children[0].name == "Yaprak"

    depth_node, reason_depth, _ = _from_cache(root, 0, max_depth=1, max_elements=10, count=[0], module=mod)
    assert reason_depth == "max_depth"
    assert depth_node.children[0].children == ()

    elem_node, reason_elem, _ = _from_cache(root, 0, max_depth=5, max_elements=2, count=[0], module=mod)
    assert reason_elem == "max_elements"
    assert len(elem_node.children) == 1

    # Tam 4 düğümlü ağaçta max_elements=4 iken hiçbir düğüm atlanmadığı için partial None olmalı.
    exact_node, reason_exact, _ = _from_cache(root, 0, max_depth=5, max_elements=4, count=[0], module=mod)
    assert reason_exact is None
    assert len(exact_node.children) == 2

    # 3 sınırında dördüncü düğüm (sib) atlandığından partial "max_elements" olmalı.
    short_node, reason_short, _ = _from_cache(root, 0, max_depth=5, max_elements=3, count=[0], module=mod)
    assert reason_short == "max_elements"
    assert len(short_node.children) == 1


def test_read_window_normal_unavailable_and_breadth_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _fake_module()
    assert automation_condition(object(), mod) == "TRUE_COND"

    client = UiaClient(200)
    try:
        c1 = FakeElement({"UIA_ControlTypePropertyId": 50000, "UIA_NamePropertyId": "Bir"})
        c2 = FakeElement({"UIA_ControlTypePropertyId": 50000, "UIA_NamePropertyId": "İki"})
        root_cached = FakeElement({"UIA_ControlTypePropertyId": 50032, "UIA_NamePropertyId": "Win"}, [c1, c2])

        class BreadthElement(FakeElement):
            def __init__(
                self,
                props: dict[str, Any],
                find_children: list[Any] | None = None,
                *,
                build_exc: Exception | None = None,
                find_exc: Exception | None = None,
            ) -> None:
                super().__init__(props)
                self._find_children = find_children or []
                self._build_exc = build_exc
                self._find_exc = find_exc

            def BuildUpdatedCache(self, cache: Any) -> Any:
                del cache
                if self._build_exc is not None:
                    raise self._build_exc
                return root_cached

            def FindAllBuildCache(self, scope: Any, cond: Any, cache: Any) -> FakeCollection:
                del scope, cond, cache
                if self._find_exc is not None:
                    raise self._find_exc
                return FakeCollection(self._find_children)

        state = {"root": BreadthElement({"UIA_ControlTypePropertyId": 50032})}

        class FakeAutomation:
            def ElementFromHandle(self, hwnd: int) -> Any:
                del hwnd
                return state["root"]

        monkeypatch.setattr(client, "_connect", lambda: (FakeAutomation(), mod, "CACHE"))

        # 1) Normal önbellekli okuma.
        t_ok = client.read_window(1, max_depth=5, max_elements=50)
        assert t_ok.partial_reason is None
        assert len(t_ok.root.children) == 2

        # 2) Pencere artık kullanılabilir değil -> DriverError.
        state["root"] = BreadthElement({}, build_exc=ComError("gone", -2147220991))
        with pytest.raises(DriverError, match="kullanılabilir değil"):
            client.read_window(1, max_depth=5, max_elements=50)

        # 3) BuildUpdatedCache zaman aşımı -> _breadth yedek yoluna geçer (normal ve max_depth).
        b_child = BreadthElement({"UIA_ControlTypePropertyId": 50000, "UIA_NamePropertyId": "Alt"})
        state["root"] = BreadthElement(
            {"UIA_ControlTypePropertyId": 50032, "UIA_NamePropertyId": "Kök"},
            find_children=[b_child],
            build_exc=ComError("slow", -2146233083),
        )
        t_breadth = client.read_window(1, max_depth=3, max_elements=10)
        assert t_breadth.partial_reason is None
        assert [c.name for c in t_breadth.root.children] == ["Alt"]
        assert client.read_window(1, max_depth=1, max_elements=10).partial_reason == "max_depth"

        # 4) _breadth max_elements sınırı.
        b_c2 = BreadthElement({"UIA_ControlTypePropertyId": 50000, "UIA_NamePropertyId": "İki"})
        state["root"] = BreadthElement(
            {"UIA_ControlTypePropertyId": 50032},
            find_children=[b_child, b_c2],
            build_exc=ComError("slow", -2146233083),
        )
        t_elems = client.read_window(1, max_depth=5, max_elements=2)
        assert t_elems.partial_reason == "max_elements"
        assert len(t_elems.root.children) == 1

        # 5) _breadth FindAllBuildCache zaman aşımı -> partial_reason="timeout".
        state["root"] = BreadthElement(
            {"UIA_ControlTypePropertyId": 50032},
            build_exc=ComError("slow", -2146233083),
            find_exc=ComError("rpc", -2147417856),
        )
        assert client.read_window(1, max_depth=5, max_elements=10).partial_reason == "timeout"
    finally:
        client.close()


def test_element_at_and_set_value(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _fake_module()
    client = UiaClient(200)
    try:

        class FakePattern:
            def __init__(self) -> None:
                self.CurrentValue = ""

            def SetValue(self, text: str) -> None:
                self.CurrentValue = text

            def QueryInterface(self, interface: Any) -> FakePattern:
                return self

        el_box: dict[str, Any] = {
            "el": FakeElement(
                {
                    "UIA_ControlTypePropertyId": 50004,
                    "UIA_IsValuePatternAvailablePropertyId": True,
                    "UIA_ValueIsReadOnlyPropertyId": False,
                    "UIA_ValueValuePropertyId": "eski",
                },
                pid=11,
                pattern=FakePattern(),
            )
        }

        class FakeAutomation:
            def ElementFromPoint(self, pt: tuple[int, int]) -> Any:
                del pt
                res = el_box["el"]
                if isinstance(res, Exception):
                    raise res
                return res

        monkeypatch.setattr(client, "_connect", lambda: (FakeAutomation(), mod, "CACHE"))

        node = client.element_at(10, 20)
        assert node is not None
        assert node.value == "eski"
        assert client.set_value(10, 20, "yeni", frozenset({11})) == "yeni"

        el_box["el"] = FakeElement(
            {"UIA_IsValuePatternAvailablePropertyId": True, "UIA_ValueIsReadOnlyPropertyId": True},
            pid=11,
        )
        assert client.set_value(10, 20, "yeni", frozenset({11})) is None

        el_box["el"] = FakeElement({"UIA_IsValuePatternAvailablePropertyId": False}, pid=11)
        assert client.set_value(10, 20, "yeni", frozenset({11})) is None

        el_box["el"] = FakeElement({}, pid=999)
        with pytest.raises(DriverError, match="hedef sürece ait değil"):
            client.set_value(10, 20, "yeni", frozenset({11}))

        el_box["el"] = ComError("gone", -2147220991)
        assert client.element_at(10, 20) is None
    finally:
        client.close()


def test_worker_com_init_and_uninit_with_fake_comtypes(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, Any]] = []
    fake_comtypes = SimpleNamespace(
        COINIT_MULTITHREADED=0,
        CoInitializeEx=lambda flag: calls.append(("init", flag)),
        CoUninitialize=lambda: calls.append(("uninit", None)),
    )
    monkeypatch.setitem(sys.modules, "comtypes", fake_comtypes)
    monkeypatch.setattr(uia_mod, "IS_WINDOWS", True)

    client = UiaClient(200)
    try:
        assert client._call(lambda: "hazir") == "hazir"
    finally:
        client.close()
        client._thread.join(timeout=2.0)

    assert calls == [("init", 0), ("uninit", None)]


def test_worker_com_changed_mode_swallowed_and_non_windows_skips(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fail_changed_mode(flag: int) -> None:
        del flag
        calls.append("init")
        err = OSError("RPC_E_CHANGED_MODE")
        err.hresult = -2147417850  # type: ignore[attr-defined]
        raise err

    fake_comtypes = SimpleNamespace(
        COINIT_MULTITHREADED=0,
        CoInitializeEx=fail_changed_mode,
        CoUninitialize=lambda: calls.append("uninit"),
    )
    monkeypatch.setitem(sys.modules, "comtypes", fake_comtypes)
    monkeypatch.setattr(uia_mod, "IS_WINDOWS", True)

    client = UiaClient(200)
    try:
        assert client._call(lambda: 99) == 99
    finally:
        client.close()
        client._thread.join(timeout=2.0)

    assert calls == ["init"]

    # Windows değilse COM başlatma/kapatma çağrılmaz.
    calls.clear()
    monkeypatch.setattr(uia_mod, "IS_WINDOWS", False)
    non_win = UiaClient(200)
    try:
        assert non_win._call(lambda: 7) == 7
    finally:
        non_win.close()
        non_win._thread.join(timeout=2.0)
    assert calls == []


def test_window_gone_preserved_and_unexpected_hresult_mapped(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _fake_module()
    assert isinstance(_convert_error(WindowGone("kapandi")), WindowGone)
    assert isinstance(_convert_error(ComError("hwnd", -2147023496)), WindowGone)  # 0x80070578

    client = UiaClient(200)
    try:

        class BadRoot:
            def __init__(self, exc: Exception) -> None:
                self._exc = exc

            def BuildUpdatedCache(self, cache: Any) -> Any:
                del cache
                raise self._exc

        box: dict[str, Exception] = {"exc": ComError("unexpected", -2147418113)}

        class FakeAutomation:
            def ElementFromHandle(self, hwnd: int) -> Any:
                del hwnd
                return BadRoot(box["exc"])

        monkeypatch.setattr(client, "_connect", lambda: (FakeAutomation(), mod, "CACHE"))
        with pytest.raises(WindowGone):
            client.read_window(1, max_depth=3, max_elements=10)

        box["exc"] = ComError("invalid_hwnd", -2147023496)
        with pytest.raises(WindowGone):
            client.read_window(1, max_depth=3, max_elements=10)
    finally:
        client.close()


def test_from_cache_counts_skipped_children_and_nodes_read(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _fake_module()
    good = FakeElement({"UIA_ControlTypePropertyId": 50000, "UIA_NamePropertyId": "İyi"})

    class FailingCollection(FakeCollection):
        def GetElement(self, index: int) -> Any:
            if index == 0:
                raise RuntimeError("öğe okunamadı")
            return super().GetElement(index)

    class RootElement(FakeElement):
        def BuildUpdatedCache(self, cache: Any) -> Any:
            del cache
            return self

        def GetCachedChildren(self) -> Any:
            return FailingCollection(self.children)

    root = RootElement(
        {"UIA_ControlTypePropertyId": 50032, "UIA_NamePropertyId": "Win"},
        [FakeElement({}), good],
    )

    class FakeAutomation:
        def ElementFromHandle(self, hwnd: int) -> Any:
            del hwnd
            return root

    client = UiaClient(200)
    try:
        monkeypatch.setattr(client, "_connect", lambda: (FakeAutomation(), mod, "CACHE"))
        tree = client.read_window(1, max_depth=5, max_elements=10)
        assert tree.skipped_children == 1
        assert tree.nodes_read == 2
        assert [c.name for c in tree.root.children] == ["İyi"]
    finally:
        client.close()
