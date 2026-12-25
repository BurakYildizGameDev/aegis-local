"""Koşu sırasında bellek dökümü: ne zaman alınır, ne bildirir, geride ne bırakır (ADR 0061)."""

from __future__ import annotations

from typing import Any

from aegis.drivers.android.adb import CompletedCommand
from aegis.drivers.android.holders import MAX_DUMPS, REMOTE, HolderProbe

from .fakes import FakeAdb, done
from .test_heap import Dump


class _Phone(FakeAdb):
    def __init__(self, dump: bytes, answer: str = "") -> None:
        super().__init__()
        self.dump, self.answer = dump, answer
        self.shell_handler = self._heap

    def _heap(self, argv: list[str]) -> CompletedCommand | None:
        if argv[0] == "stat":
            return done(f"{len(self.dump)}\n")
        return done(self.answer) if argv[:2] == ["am", "dumpheap"] else None

    def exec_out(self, *argv: str, timeout_s: float | None = None) -> bytes:
        assert argv == ("cat", REMOTE)
        return self.dump

    @property
    def dumps(self) -> int:
        return sum("dumpheap" in c[-1] for c in self.calls)


def leaking(by_app: bool) -> bytes:
    d = Dump()
    screens = [d.new(d.main, mDestroyed=1) for _ in range(2)]
    d.root(
        d.klass("com.x.Keep" if by_app else "android.app.Keep", d.object, statics={"all": d.array(*screens)})
    )
    return d.bytes()


class _Probe:
    """Ölçümler 8 sn arayla."""

    def __init__(self, phone: _Phone) -> None:
        self.time = 0.0
        self.inner = HolderProbe(phone, "com.x", lambda _s: None, lambda: self.time)

    def sample(self, pid: int, excess: int) -> dict[str, Any] | None:
        self.time += 8.0
        return self.inner.sample(pid, excess)


def probe(phone: _Phone) -> _Probe:
    return _Probe(phone)


def test_dump_is_taken_only_when_the_excess_lasts_and_is_deleted() -> None:
    phone = _Phone(leaking(by_app=True))
    asked = probe(phone)
    assert [asked.sample(7, n) for n in (0, 2, 0, 1, 2)] == [None] * 5
    notice = asked.sample(7, 2)
    assert notice is not None
    assert (notice["held_by_app"], notice["held_by_system"]) == (2, 0)
    assert notice["holders"][0]["activity"] == ".MainActivity"
    assert notice["holders"][0]["path"][0] == "com.x.Keep.all"
    assert phone.calls[-1] == ("shell", f"rm -f {REMOTE}")
    assert notice["confirmed"] is False
    assert asked.sample(7, 2) is None  # 8 sn: kısa süreli bir zamanlayıcı hâlâ tutuyor olabilir
    again = asked.sample(7, 2)
    assert again is not None
    assert again["confirmed"] is True
    assert asked.sample(7, 9) is None  # kanıtlandı: aynı süreçte yeniden sorulmaz
    assert phone.dumps == 2


def test_short_timer_that_lets_go_is_not_confirmed() -> None:
    """No Thanks: açılış ekranını 5 sn'lik sayaç tutuyordu; ikinci bakışta yalnız Android tutuyor."""
    phone = _Phone(leaking(by_app=True))
    asked = probe(phone)
    assert asked.sample(7, 2) is None
    assert asked.sample(7, 2) is not None
    phone.dump = leaking(by_app=False)
    assert asked.sample(7, 2) is None
    second = asked.sample(7, 2)
    assert second is not None
    assert (second["confirmed"], second["held_by_app"]) == (False, 0)


def test_last_look_before_the_tool_kills_the_process() -> None:
    """Kör tur: Pocket Sense'in ekranları arka planda birikti, araç süreci 1 sn sonra öldürdü."""
    phone = _Phone(leaking(by_app=True))
    asked = probe(phone)
    assert [asked.inner.sample(7, n, foreground=False) for n in (0, 3, 4)] == [None] * 3
    assert phone.dumps == 0  # arka planda ölçüm sırasında döküm alınmaz
    assert asked.inner.before_kill((8,)) is None  # başka süreç
    notice = asked.inner.before_kill((7,))
    assert notice is not None
    assert (notice["pid"], notice["held_by_app"], notice["confirmed"]) == (7, 2, False)
    assert asked.inner.before_kill((7,)) is None  # az önce bakıldı: aynı süreçte 12 sn dolmadan yinelenmez
    asked.time += 12.0
    later = asked.inner.before_kill((7,))
    assert later is not None
    assert later["confirmed"] is True
    assert phone.dumps == 2


def test_no_last_look_without_a_sign_of_a_leak() -> None:
    phone = _Phone(leaking(by_app=False))
    asked = probe(phone)
    assert asked.inner.before_kill((7,)) is None  # henüz ölçüm yok
    asked.sample(7, 1)
    assert asked.inner.before_kill((7,)) is None
    asked.sample(7, 2)
    assert asked.inner.before_kill((7,)) is not None
    assert asked.inner.before_kill((7,)) is None  # Android tutuyor: sayı artmadan yeniden sorulmaz
    assert phone.dumps == 1


def test_same_holder_in_the_next_process_does_not_confirm() -> None:
    """Her açılışta yeniden kurulan kısa sayaç, iki süreçte de görüldü diye kalıcı sayılmaz."""
    phone = _Phone(leaking(by_app=True))
    asked = probe(phone)
    notices = [asked.sample(pid, 2) for pid in (7, 7, 8, 8)]
    assert [n["confirmed"] for n in notices if n is not None] == [False, False]


def test_android_held_screens_are_asked_again_only_when_more_pile_up() -> None:
    phone = _Phone(leaking(by_app=False))
    asked = probe(phone)
    notices = [asked.sample(7, n) for n in (2, 2, 3, 3, 4, 4)]
    assert [n is not None for n in notices] == [False, True, False, False, False, True]
    assert notices[1] is not None
    assert (notices[1]["held_by_app"], notices[1]["held_by_system"]) == (0, 2)


def test_failed_dump_is_reported_and_dumps_are_limited() -> None:
    phone = _Phone(b"", answer="Error: Process not debuggable")
    asked = probe(phone)
    notices = [asked.sample(pid, 2) for pid in range(1, 9) for _ in range(2)]
    errors = [n["error"] for n in notices if n is not None]
    assert len(errors) == phone.dumps == MAX_DUMPS
    assert "not debuggable" in errors[0]
