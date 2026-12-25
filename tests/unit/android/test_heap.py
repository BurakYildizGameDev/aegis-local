"""Bellek dökümünde kapatılmış Activity'yi kim tutuyor (ADR 0061)."""

from __future__ import annotations

import struct
from typing import Any

import pytest

from aegis.drivers.android.heap import HeapError, held_activities


class Dump:
    """En küçük HPROF: sınıflar, örnekler, nesne dizileri, kökler."""

    def __init__(self) -> None:
        self.next = 0x100
        self.strings = b""
        self.body = b""
        self.parents: dict[int, tuple[int, list[tuple[str, int]]]] = {}
        base = self.klass("java.lang.Object")
        self.object = base
        self.reference = self.klass("java.lang.ref.Reference", base, ["referent"])
        self.view = self.klass("android.view.View", base, ["mContext"])
        activity = self.klass("android.app.Activity", base, booleans=["mDestroyed"])
        self.main = self.klass("com.x.MainActivity", activity)

    def id(self) -> int:
        self.next += 4
        return self.next

    def text(self, value: str) -> int:
        name = self.id()
        raw = value.encode()
        self.strings += struct.pack(">BIII", 1, 0, 4 + len(raw), name) + raw
        return name

    def klass(
        self,
        name: str,
        parent: int = 0,
        fields: list[str] | None = None,
        statics: dict[str, int] | None = None,
        booleans: list[str] | None = None,
        loader: int = 0,
    ) -> int:
        identity = self.id()
        named = self.text(name)
        self.strings += struct.pack(">BIIIIII", 2, 0, 16, 1, identity, 0, named)
        own = [(f, 2) for f in fields or []] + [(b, 4) for b in booleans or []]
        self.parents[identity] = (parent, own)
        self.body += struct.pack(">BIIIIIIIII", 0x20, identity, 0, parent, loader, 0, 0, 0, 0, 0)
        self.body += struct.pack(">HH", 0, len(statics or {}))
        for key, value in (statics or {}).items():
            self.body += struct.pack(">IBI", self.text(key), 2, value)
        self.body += struct.pack(">H", len(own))
        for key, kind in own:
            self.body += struct.pack(">IB", self.text(key), kind)
        return identity

    def new(self, kind: int, **values: Any) -> int:
        identity, data, at = self.id(), b"", kind
        while at:
            parent, own = self.parents[at]
            for name, sort in own:
                data += struct.pack(">I" if sort == 2 else ">B", values.get(name, 0))
            at = parent
        self.body += struct.pack(">BIIII", 0x21, identity, 0, kind, len(data)) + data
        return identity

    def array(self, *items: int) -> int:
        identity = self.id()
        self.body += struct.pack(f">BIIII{len(items)}I", 0x22, identity, 0, len(items), self.object, *items)
        return identity

    def root(self, identity: int, tag: int = 0x05, extra: int = 0) -> None:
        self.body += struct.pack(">BI", tag, identity) + b"\0" * extra

    def bytes(self) -> bytes:
        noise = struct.pack(">BIIIB", 0x23, self.id(), 0, 3, 8) + b"abc" + struct.pack(">BII", 0xFE, 1, 0)
        body = noise + self.body
        head = b"JAVA PROFILE 1.0.3\0" + struct.pack(">IQ", 4, 0)
        return head + self.strings + struct.pack(">BII", 0x1C, 0, len(body)) + body + b"\x2c" + b"\0" * 8


def test_app_listener_list_holds_the_closed_screen() -> None:
    d = Dump()
    screen = d.new(d.main, mDestroyed=1)
    listener = d.new(d.klass("com.x.Main$Listener", d.object, ["this$0"]), **{"this$0": screen})
    prefs = d.klass("com.x.Prefs", d.object, statics={"listeners": d.array(0, listener)})
    d.root(d.array(prefs), tag=0x01, extra=4)
    [held] = held_activities(d.bytes())
    assert (held.activity, held.by_app) == ("com.x.MainActivity", True)
    assert held.path == ("com.x.Prefs.listeners", "java.lang.Object[]", "com.x.Main$Listener.this$0")


def test_android_itself_holds_the_screen() -> None:
    """Wortmühle: Android 14'ün UiModeManager hatası. Ekranın kendi görünümü de uygulamayı suçlu yapmaz."""
    d = Dump()
    screen = d.new(d.main, mDestroyed=1)
    manager = d.new(d.klass("android.app.UiModeManager", d.object, ["mContext"]), mContext=screen)
    board = d.new(d.klass("com.x.BoardView", d.view), mContext=screen)
    d.root(manager, tag=0x01, extra=4)
    d.root(board, tag=0x01, extra=4)
    [held] = held_activities(d.bytes())
    assert (held.by_app, held.path) == (False, ("android.app.UiModeManager.mContext",))


def test_generated_class_of_the_system_is_not_the_app() -> None:
    """İkinci kör tur, ConnectFour: `$Proxy0` Android'in yükleyicisinden geliyordu, uygulamanın sayıldı."""
    d = Dump()
    screen = d.new(d.main, mDestroyed=1)
    boot = d.new(d.klass("java.lang.BootClassLoader", d.object))
    app = d.new(d.klass("dalvik.system.PathClassLoader", d.object))
    d.root(d.klass("$Proxy0", d.object, statics={"x": screen}, loader=boot))
    assert [h.by_app for h in held_activities(d.bytes())] == [False]
    d.root(d.klass("$Proxy1", d.object, statics={"x": screen}, loader=app))
    assert [h.by_app for h in held_activities(d.bytes())] == [True]


def test_app_path_is_found_behind_a_shorter_android_path() -> None:
    d = Dump()
    screen = d.new(d.main, mDestroyed=1)
    d.root(d.new(d.klass("android.app.UiModeManager", d.object, ["mContext"]), mContext=screen))
    cache = d.klass("com.x.Cache", d.object, statics={"last": d.array(d.array(screen))})
    d.root(d.array(cache))
    [held] = held_activities(d.bytes())
    assert held.by_app
    assert held.path[0] == "com.x.Cache.last"


def test_garbage_weak_references_and_open_screens_are_not_leaks() -> None:
    d = Dump()
    waiting, weak = d.new(d.main, mDestroyed=1), d.new(d.main, mDestroyed=1)
    d.root(waiting, tag=0x8A)
    d.root(d.new(d.reference, referent=weak))
    d.root(d.new(d.main))
    assert held_activities(d.bytes()) == []


def test_only_the_holder_is_named_not_screens_held_through_another() -> None:
    d = Dump()
    screen = d.new(d.main, mDestroyed=1)
    d.root(d.klass("com.x.Keep", d.object, statics={"a": screen, "b": screen}))
    assert [h.path for h in held_activities(d.bytes())] == [("com.x.Keep.a",)]


@pytest.mark.parametrize("data", [b"", b"JAVA PROFILE 1.0.3\0", b"PK\3\4", Dump().bytes()[:-40]])
def test_broken_dump_is_an_error_not_an_answer(data: bytes) -> None:
    with pytest.raises(HeapError):
        held_activities(data)
