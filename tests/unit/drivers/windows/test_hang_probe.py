"""Windows donma yoklaması birim testleri (sahte saat, ADR 0043 §4 / İş 4)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.errors import DriverTimeout
from aegis.core.models import DeviceEventType
from aegis.drivers.windows import driver as driver_mod
from aegis.drivers.windows.types import RawTree, WindowInfo


class _FakeProc:
    def __init__(self, win: WindowInfo) -> None:
        self._win = win

    def pids(self) -> set[int]:
        return {self._win.pid}

    def windows(self) -> list[WindowInfo]:
        return [self._win]


def _setup_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    start: float = 0.0,
) -> tuple[driver_mod.WindowsDriver, FakeClock, dict[str, Any], list[tuple[str, int]]]:
    clock = FakeClock(start=start)
    win = WindowInfo(77, 11, "app.exe", "Form", "MainForm", (0, 0, 100, 100))
    state: dict[str, Any] = {"is_hung": False, "responsive": True, "smt_advance_s": 0.0}
    probes: list[tuple[str, int]] = []

    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", True)
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: 77)
    monkeypatch.setattr(driver_mod.win32, "window_info", lambda hwnd: win if hwnd == 77 else None)

    def fake_is_hung(hwnd: int) -> bool:
        probes.append(("is_hung", hwnd))
        return bool(state["is_hung"])

    def fake_smt(hwnd: int, timeout_ms: int = 5000) -> bool:
        del hwnd
        probes.append(("smt", timeout_ms))
        if state["smt_advance_s"]:
            clock.advance(float(state["smt_advance_s"]))
        return bool(state["responsive"])

    monkeypatch.setattr(driver_mod.win32, "is_hung", fake_is_hung)
    monkeypatch.setattr(driver_mod.win32, "send_message_timeout_null", fake_smt)

    drv = driver_mod.WindowsDriver(RunConfig(), clock, tmp_path, allow_unisolated=True)
    drv.proc = _FakeProc(win)  # type: ignore[assignment]
    drv._last_target_hwnd = 77
    drv._last_target_window_name = "mainForm"
    return drv, clock, state, probes


def test_hang_probe_constants() -> None:
    assert driver_mod.HANG_PROBE_TIMEOUT_MS == 250
    assert driver_mod.HANG_THRESHOLD_S == 5.0
    assert driver_mod.HANG_PROBE_MIN_INTERVAL_S == 1.0


def test_busy_shorter_than_threshold_emits_no_anr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drv, clock, state, probes = _setup_probe(tmp_path, monkeypatch, start=10.0)
    state["responsive"] = False
    state["smt_advance_s"] = 0.25

    assert drv.drain_events() == []
    clock.advance(2.0)
    assert drv.drain_events() == []
    clock.advance(2.0)
    assert drv.drain_events() == []

    # 5 sn dolmadan uygulama toparlanırsa ANR üretilmez ve sayaç sıfırlanır.
    clock.advance(1.0)
    state["responsive"] = True
    state["smt_advance_s"] = 0.0
    assert drv.drain_events() == []
    assert drv._hang_since is None

    smt_timeouts = [val for kind, val in probes if kind == "smt"]
    assert smt_timeouts
    assert all(timeout_ms <= 250 for timeout_ms in smt_timeouts)


def test_sustained_unresponsiveness_emits_single_anr_and_resets_on_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drv, clock, state, probes = _setup_probe(tmp_path, monkeypatch, start=50.0)
    state["responsive"] = False
    state["smt_advance_s"] = 0.25

    assert drv.drain_events() == []  # t=50.0 -> 50.25
    clock.advance(2.0)
    assert drv.drain_events() == []  # t=52.25 -> 52.50
    clock.advance(2.5)
    # t=55.00 -> 55.25 (duration=5.25 >= 5.0): (W9b) takılma bekleyen olur, olay düzelince gelir.
    assert drv.drain_events() == []
    assert drv._hang_pending is not None

    # Donma sürerken olay üretilmez.
    clock.advance(2.0)
    assert drv.drain_events() == []

    # Rapor edilmiş donma is_hung=True ile sürerken SendMessageTimeout çağrılmaz.
    probes.clear()
    clock.advance(2.0)
    state["is_hung"] = True
    assert drv.drain_events() == []
    assert probes == [("is_hung", 77)]

    # Toparlanınca (is_hung=False + 250 ms yoklama True) tek ANR gelir ve sıfırlanır.
    probes.clear()
    clock.advance(1.5)
    state["is_hung"] = False
    state["responsive"] = True
    state["smt_advance_s"] = 0.0
    events = drv.drain_events()
    assert len(events) == 1
    assert events[0].type is DeviceEventType.ANR
    assert events[0].timestamp == pytest.approx(55.25)  # eşiğin dolduğu an
    assert events[0].metadata["duration_s"] == pytest.approx(11.0)
    assert events[0].metadata["recovered"] is True
    assert events[0].metadata["is_hung"] is False
    assert events[0].metadata["send_message_timeout"] is True
    assert probes == [("is_hung", 77), ("smt", 250)]
    assert drv._hang_since is None
    assert drv._hang_reported is False

    # Yeniden donarsa (is_hung=True) yeni takılma; düzelmezse HANG_CONFIRM_S sonra "düzelmedi" bildirilir.
    probes.clear()
    clock.advance(1.5)
    state["is_hung"] = True
    state["responsive"] = False
    assert drv.drain_events() == []
    assert probes == [("is_hung", 77)]
    clock.advance(driver_mod.HANG_CONFIRM_S)
    second = drv.drain_events()
    assert len(second) == 1
    assert second[0].metadata["duration_s"] >= driver_mod.HANG_CONFIRM_S
    assert second[0].metadata["recovered"] is False
    assert second[0].metadata["is_hung"] is True
    clock.advance(5.0)
    assert drv.drain_events() == []  # aynı takılma bir kez


def test_rate_limit_prevents_second_probe_within_one_second_and_after_uia_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drv, clock, state, probes = _setup_probe(tmp_path, monkeypatch, start=0.0)
    state["responsive"] = False

    # İlk çağrı yoklar; 1 sn dolmadan ikinci çağrı hiçbir Win32 yoklaması yapmaz.
    assert drv.drain_events() == []
    assert len(probes) == 2
    probes.clear()

    clock.advance(0.4)
    assert drv.drain_events() == []
    assert probes == []

    clock.advance(0.59)
    assert drv.drain_events() == []
    assert probes == []

    # 1.0 sn geçince yeniden yoklar.
    clock.advance(0.02)
    assert drv.drain_events() == []
    assert probes == [("is_hung", 77), ("smt", 250)]

    # get_screen UIA DriverTimeout sonrası aynı adımdaki drain_events ikinci yoklama yapmaz.
    class TimeoutUia:
        def read_window(self, *args: Any, **kwargs: Any) -> RawTree:
            clock.advance(3.0)
            raise DriverTimeout("UIA zaman aşımı")

    drv.uia = TimeoutUia()  # type: ignore[assignment]
    probes.clear()
    state["is_hung"] = True
    with pytest.raises(DriverTimeout):
        drv.get_screen()
    assert probes == [("is_hung", 77)]

    probes.clear()
    assert drv.drain_events() == []  # yoklama sınırı: ikinci yoklama yok, takılma bekliyor
    assert probes == []
    clock.advance(driver_mod.HANG_CONFIRM_S)
    events = drv.drain_events()
    assert len(events) == 1
    assert events[0].type is DeviceEventType.ANR
    assert events[0].metadata["recovered"] is False


def test_hang_records_the_action_before_it_and_survives_process_death(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(W9b) ANR olayı takılmadan önceki aksiyonu taşır; takılıyken süreç ölürse olay kaybolmaz."""
    drv, clock, state, _ = _setup_probe(tmp_path, monkeypatch, start=0.0)
    drv._recent_actions.extend(
        [(-7.0, "system", "theme_change", "theme_toggle"), (0.5, "tap", "", "")]  # dokunma takılmadan sonra
    )
    clock.advance(1.0)
    state["is_hung"] = True
    state["responsive"] = False
    assert drv.drain_events() == []  # IsHungAppWindow: en az 5 sn takılı, bekleyen
    pending = drv._hang_pending
    assert pending is not None
    assert pending.start == pytest.approx(-4.0)

    drv.proc = type(
        "Dead", (), {"pids": lambda self: set(), "windows": lambda self: [], "exit_code": lambda self: None}
    )()  # type: ignore[assignment]
    events = drv.drain_events()
    assert len(events) == 1
    meta = events[0].metadata
    assert meta["recovered"] is None
    assert meta["after_action"] == "system"
    assert meta["after_stress"] == "theme_change"
    assert meta["after_command"] == "theme_toggle"
    assert meta["since_action_s"] == pytest.approx(3.0)
