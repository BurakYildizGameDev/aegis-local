"""Gerçek Windows Event Log 1026/1000 fixture'ları ile parmak izi golden testleri (ADR 0043)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.events import RunEvent
from aegis.core.fingerprint import normalize_dotnet_stack
from aegis.core.models import Action, DeviceEventType
from aegis.drivers.windows import driver as driver_mod
from aegis.drivers.windows.eventlog import WinEvent, parse_events
from aegis.drivers.windows.ntstatus import ExitInfo
from aegis.oracles.base import CanaryLookup
from aegis.oracles.crash import CrashOracle

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "windows" / "eventlog"
EXPECTED_1026_KEY = "System.ArgumentException|AegisTargetWin.EditorForm.Save|AegisTargetWin.Program.Main"


class _SingleBatchReader:
    def __init__(self, events: list[WinEvent]) -> None:
        self._events = list(events)

    def poll(self, *, exe_names: Any = (), pids: Any = ()) -> list[WinEvent]:
        del exe_names, pids
        batch, self._events = self._events, []
        return batch


class _OracleCtx:
    def __init__(self, app_id: str | None) -> None:
        self.config = RunConfig()
        self.clock = FakeClock()
        self.app_id = app_id

    def recent_events(self, kinds: set[str], window_s: float) -> list[RunEvent]:
        del kinds, window_s
        return []

    def recent_actions(self, n: int) -> list[Action]:
        del n
        return []

    def canary_registry(self) -> CanaryLookup:
        raise NotImplementedError


def _make_driver(tmp_path: Path, events: list[WinEvent]) -> driver_mod.WindowsDriver:
    drv = driver_mod.WindowsDriver(
        RunConfig(), FakeClock(start=10.0), tmp_path, allow_unisolated=True, eventlog_wait_s=0.1
    )
    drv._eventlog = _SingleBatchReader(events)  # type: ignore[assignment]
    return drv


def test_real_event_1026_dotnet_fingerprint_golden(tmp_path: Path) -> None:
    ev_1026 = parse_events((FIXTURES / "event_1026.xml").read_text(encoding="utf-8"))[0]
    assert normalize_dotnet_stack(ev_1026.text, ["AegisTargetWin"]) == EXPECTED_1026_KEY

    drv = _make_driver(tmp_path, [ev_1026])
    emitted = drv._exit_events(0xE0434352)
    crash = next(ev for ev in emitted if ev.type is DeviceEventType.CRASH_MANAGED)
    assert crash.metadata["stack_format"] == "dotnet"

    run_ev = RunEvent(seq=1, ts=10.0, kind="device_event", data={"event": crash.model_dump(mode="json")})
    [finding] = CrashOracle().on_event(_OracleCtx("AegisTargetWin"), run_ev)
    assert finding.rule_id == "STAB-CRASH-001"
    assert finding.fingerprint_key == EXPECTED_1026_KEY


def test_real_event_1000_native_fingerprint_golden(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    evs_1000 = parse_events((FIXTURES / "event_1000.xml").read_text(encoding="utf-8"))
    assert len(evs_1000) == 3

    ev_buf = evs_1000[1]  # 0xC0000409 AegisTargetNative.exe
    ev_stk = evs_1000[2]  # 0xC00000FD AegisTargetNative.exe

    for code, ev, expected_signal in (
        (0xC0000409, ev_buf, "STATUS_STACK_BUFFER_OVERRUN|aegistargetnative.exe"),
        (0xC00000FD, ev_stk, "STATUS_STACK_OVERFLOW|aegistargetnative.exe"),
    ):
        drv = _make_driver(tmp_path, [ev])
        crash = next(e for e in drv._exit_events(code) if e.type is DeviceEventType.CRASH_NATIVE)
        assert crash.metadata["signal"] == expected_signal
        assert crash.metadata["offset"] == ev.offset
        assert ev.offset in crash.raw

        run_ev = RunEvent(seq=2, ts=10.0, kind="device_event", data={"event": crash.model_dump(mode="json")})
        [finding] = CrashOracle().on_event(_OracleCtx("AegisTargetNative"), run_ev)
        assert finding.rule_id == "STAB-CRASH-002"
        assert finding.fingerprint_key == expected_signal

    # Farklı ofset aynı anahtarı üretir (ofset anahtara girmez, kanıtta kalır).
    shifted = replace(ev_buf, offset="0000000000009999")
    drv_shifted = _make_driver(tmp_path, [shifted])
    crash_shifted = next(
        e for e in drv_shifted._exit_events(0xC0000409) if e.type is DeviceEventType.CRASH_NATIVE
    )
    assert crash_shifted.metadata["signal"] == "STATUS_STACK_BUFFER_OVERRUN|aegistargetnative.exe"
    assert crash_shifted.metadata["offset"] == "0000000000009999"

    # Event 1000 yoksa signal yalnızca NTSTATUS adıdır.
    drv_no_1000 = _make_driver(tmp_path, [])
    crash_no_1000 = next(
        e for e in drv_no_1000._exit_events(0xC0000005) if e.type is DeviceEventType.CRASH_NATIVE
    )
    assert crash_no_1000.metadata["signal"] == "STATUS_ACCESS_VIOLATION"

    # UNKNOWN NTSTATUS adında onaltılık kod kullanılır.
    monkeypatch.setattr(
        driver_mod.ntstatus,
        "describe",
        lambda _code: ExitInfo("0xDEAD0001", "UNKNOWN", "native_crash"),
    )
    drv_unknown = _make_driver(tmp_path, [ev_buf])
    crash_unknown = next(
        e for e in drv_unknown._exit_events(0xDEAD0001) if e.type is DeviceEventType.CRASH_NATIVE
    )
    assert crash_unknown.metadata["signal"] == "0xDEAD0001|aegistargetnative.exe"

    drv_unknown_no_ev = _make_driver(tmp_path, [])
    crash_unknown_no_ev = next(
        e for e in drv_unknown_no_ev._exit_events(0xDEAD0001) if e.type is DeviceEventType.CRASH_NATIVE
    )
    assert crash_unknown_no_ev.metadata["signal"] == "0xDEAD0001"


def test_flutter_crash_is_marked_only_when_it_can_be_the_known_engine_bug(tmp_path: Path) -> None:
    """AppFlowy: yedi çökmenin yedisi de Flutter'ın erişilebilirlik kodundaydı (ADR 0069)."""
    ev = parse_events((FIXTURES / "event_1000.xml").read_text(encoding="utf-8"))[1]

    def marked(code: int, *, seen: bool = True, module: str | None = None) -> bool:
        drv = _make_driver(tmp_path, [replace(ev, module=module)] if module else [])
        drv._flutter_seen = seen
        crash = next(e for e in drv._exit_events(code) if e.type is DeviceEventType.CRASH_NATIVE)
        return bool(crash.metadata.get("flutter_accessibility"))

    assert marked(0xC000041D)
    assert marked(0xC0000005, module="flutter_windows.dll")
    assert not marked(0xC0000005, module="eklenti.dll")  # hatanın yeri biliniyor, Flutter değil
    assert not marked(0xC0000409)
    assert not marked(0xC000041D, seen=False)
