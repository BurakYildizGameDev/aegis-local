from __future__ import annotations

import ctypes
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psutil
import pytest

from aegis.core.models import ElementType
from aegis.drivers.windows import jab


def _node(role: str, **kwargs: object) -> jab.JabNode:
    values: dict[str, object] = {
        "name": role,
        "description": "description",
        "states": frozenset({"showing", "enabled"}),
        "rect": (1, 2, 30, 40),
        "path": "0",
        "has_action": False,
    }
    values.update(kwargs)
    return jab.JabNode(role=role, **values)  # type: ignore[arg-type]


def test_bridge_support(tmp_path: Path) -> None:
    assert jab.bridge_support(tmp_path) == "no_release"
    release = tmp_path / "release"
    release.write_text('MODULES="java.base java.desktop"\n', encoding="utf-8")
    assert jab.bridge_support(tmp_path) == "no_jdk_accessibility"
    release.write_text('MODULES="java.base jdk.accessibility"\n', encoding="utf-8")
    assert jab.bridge_support(tmp_path) == "no_bridge_dll"
    (tmp_path / "bin").mkdir()
    for dll in (jab.JAB_CLIENT_DLL, jab.JAB_SERVER_DLL):
        (tmp_path / "bin" / dll).touch()
    assert jab.bridge_support(tmp_path) is None


def test_awt_window_prefixes() -> None:
    assert jab.is_awt_window("SunAwtFrame")
    assert jab.is_awt_window("SunAwtDialogChild")
    assert not jab.is_awt_window("Chrome_WidgetWin_1")


def test_to_elements_mapping() -> None:
    nodes = [
        _node("push button"),
        _node("toggle button"),
        _node("check box"),
        _node("text", states=frozenset({"showing", "editable"})),
        _node("password text"),
        _node("list"),
        _node("label", has_action=True),
        _node("icon"),
        _node("panel"),
        _node("scroll bar"),
        _node("unknown role", has_action=True),
    ]
    elements = jab.to_elements(nodes)
    assert [element.element_type for element in elements] == [
        ElementType.BUTTON,
        ElementType.SWITCH,
        ElementType.CHECKBOX,
        ElementType.INPUT,
        ElementType.INPUT,
        ElementType.LIST,
        ElementType.TEXT,
        ElementType.IMAGE,
        ElementType.CONTAINER,
        ElementType.UNKNOWN,
    ]
    assert elements[3].editable
    assert elements[4].password
    assert not elements[5].clickable
    assert elements[6].clickable


def test_java_home_of(monkeypatch: pytest.MonkeyPatch) -> None:
    process = SimpleNamespace(
        name=lambda: "javaw.exe", exe=lambda: r"C:\Java\bin\javaw.exe", memory_maps=lambda: []
    )
    monkeypatch.setattr(jab.psutil, "Process", lambda _pid: process)
    assert jab.java_home_of([1]) == Path(r"C:\Java")

    process = SimpleNamespace(
        name=lambda: "app.exe", memory_maps=lambda: [SimpleNamespace(path=r"C:\Java\bin\server\jvm.dll")]
    )
    monkeypatch.setattr(jab.psutil, "Process", lambda _pid: process)
    assert jab.java_home_of([2]) == Path(r"C:\Java")

    # PATH'teki java.exe yönlendirici olabilir: yüklü jvm.dll görüntü yolundan önceliklidir.
    process = SimpleNamespace(
        name=lambda: "java.exe",
        exe=lambda: r"C:\javapath\java.exe",
        memory_maps=lambda: [SimpleNamespace(path=r"C:\Jdk\bin\server\jvm.dll")],
    )
    monkeypatch.setattr(jab.psutil, "Process", lambda _pid: process)
    assert jab.java_home_of([3]) == Path(r"C:\Jdk")

    def denied(_pid: int) -> Any:
        raise psutil.AccessDenied(1)

    monkeypatch.setattr(jab.psutil, "Process", denied)
    assert jab.java_home_of([4]) is None


def test_java_version(tmp_path: Path) -> None:
    assert jab.java_version(tmp_path) == ""
    (tmp_path / "release").write_text('JAVA_VERSION="21.0.5"\n', encoding="utf-8")
    assert jab.java_version(tmp_path) == "21.0.5"


# --- read_nodes: sahte DLL ---

BIG = 2**40  # 32 bite sığmayan tutamaç


class FakeDll:
    """Ağaç: tutamaç → (rol, durumlar, çocuklar)."""

    def __init__(self, nodes: dict[int, tuple[str, str, list[int]]]) -> None:
        self.nodes = nodes
        self.acquired: list[int] = []
        self.released: list[int] = []

    def isJavaWindow(self, hwnd: int) -> int:
        return int(hwnd == 7)

    def getAccessibleContextFromHWND(self, hwnd: int, vm: Any, root: Any) -> int:
        vm._obj.value, root._obj.value = 1, BIG
        self.acquired.append(BIG)
        return 1

    def getAccessibleContextInfo(self, vm: int, context: int, info: Any) -> int:
        role, states, children = self.nodes[context]
        out = info._obj
        out.role_en_US, out.states_en_US, out.childrenCount = role, states, len(children)
        out.name, out.x, out.y, out.width, out.height = role, 5, 6, 10, 20
        return 1

    def getAccessibleChildFromContext(self, vm: int, context: int, index: int) -> int:
        child = self.nodes[context][2][index]
        self.acquired.append(child)
        return child

    def releaseJavaObject(self, vm: int, context: int) -> None:
        self.released.append(context)


def _read(dll: FakeDll, hwnd: int = 7, **kwargs: Any) -> list[jab.JabNode]:
    values: dict[str, Any] = {"max_depth": 10, "max_elements": 100, "deadline": 1.0, "now": lambda: 0.0}
    values.update(kwargs)
    return jab.read_nodes(dll, hwnd, **values)


def _dll() -> FakeDll:
    return FakeDll(
        {
            BIG: ("frame", "enabled,visible,showing", [BIG + 1, BIG + 2, BIG + 4]),
            BIG + 1: ("menu", "enabled,visible", [BIG + 5]),  # showing değil: altına inilmez
            BIG + 2: ("panel", "enabled,showing", [BIG + 3]),
            BIG + 3: ("push button", "enabled,showing", []),
            BIG + 4: ("text", "editable,showing", []),
            BIG + 5: ("menu item", "enabled", []),
        }
    )


def test_read_nodes_skips_hidden_and_releases_everything() -> None:
    dll = _dll()
    nodes = _read(dll)
    assert [(n.role, n.path) for n in nodes] == [
        ("frame", ""),
        ("panel", "1"),
        ("push button", "1/0"),
        ("text", "2"),
    ]
    assert nodes[0].rect == (5, 6, 15, 26)
    assert BIG + 5 not in dll.acquired
    assert sorted(dll.released) == sorted(dll.acquired)


def test_read_nodes_limits() -> None:
    assert _read(_dll(), hwnd=8) == []
    assert [n.role for n in _read(_dll(), max_depth=0)] == ["frame"]
    for kwargs in ({"max_elements": 2}, {"now": lambda: 2.0}):
        dll = _dll()
        assert len(_read(dll, **kwargs)) <= 2
        assert sorted(dll.released) == sorted(dll.acquired)


def test_read_nodes_caps_children_per_node() -> None:
    children = list(range(BIG + 1, BIG + 1 + jab.MAX_CHILDREN + 50))
    nodes = {BIG: ("table", "showing", children)} | {child: ("label", "", []) for child in children}
    dll = FakeDll(nodes)  # type: ignore[arg-type]
    _read(dll)
    assert len(dll.acquired) == jab.MAX_CHILDREN + 1


def test_bind_keeps_64_bit_handles() -> None:
    names = (
        "Windows_run",
        "isJavaWindow",
        "getAccessibleContextFromHWND",
        "getAccessibleContextInfo",
        "getAccessibleChildFromContext",
        "releaseJavaObject",
    )
    dll = SimpleNamespace(**{name: SimpleNamespace() for name in names})
    jab._bind(dll)
    assert dll.getAccessibleChildFromContext.restype is ctypes.c_int64
    assert dll.releaseJavaObject.argtypes[1] is ctypes.c_int64
