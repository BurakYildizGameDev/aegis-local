"""WindowsDriver DBWIN ve Event Log LOG_MATCH / log penceresi birim testleri (ADR 0044 §4)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.models import DeviceEventType, Platform, TargetSpec
from aegis.drivers.windows import driver as driver_mod
from aegis.drivers.windows.driver import (
    EVENTLOG_TEXT_POLL_S,
    LOG_LINE_MAX,
    LOG_LINES_KEPT,
    WindowsDriver,
)
from aegis.drivers.windows.process import LaunchPlan
from aegis.drivers.windows.types import WindowInfo


class _FakeDbwinCapture:
    """WindowsDriver testleri için sahte DebugOutputCapture."""

    def __init__(
        self,
        *,
        start_ok: bool = True,
        reason: str = "",
        batches: list[list[tuple[int, str]]] | None = None,
    ) -> None:
        self._start_ok = start_ok
        self.reason = reason
        self.batches = list(batches or [])
        self.started = 0
        self.stopped = 0

    def start(self) -> bool:
        self.started += 1
        return self._start_ok

    def stop(self) -> None:
        self.stopped += 1

    def drain(self) -> list[tuple[int, str]]:
        return self.batches.pop(0) if self.batches else []


class _FakeEventLogTextReader:
    """Yalnızca `poll_text` çağrılarını kaydedip önceden tanımlı eşleşmeler dönen sahte okuyucu."""

    def __init__(
        self,
        batches: list[list[tuple[int, str, int | None, str, str]]] | None = None,
    ) -> None:
        self.batches = list(batches or [])
        self.calls: list[tuple[str, ...]] = []

    def poll_text(self, values: Sequence[str]) -> list[tuple[int, str, int | None, str, str]]:
        self.calls.append(tuple(values))
        return self.batches.pop(0) if self.batches else []


class _FakeUia:
    """Teardown ve setup testleri için sahte UI Automation istemcisi."""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class _FakeProc:
    """Bilinen PID kümesiyle çalışan sahte AppProcess."""

    def __init__(
        self,
        *,
        pids: set[int] | None = None,
        windows: list[WindowInfo] | None = None,
        plan: LaunchPlan,
    ) -> None:
        self._pids = set(pids) if pids is not None else {101}
        self._windows = list(windows or [])
        self.plan = plan
        self._popen = SimpleNamespace(pid=min(self._pids)) if self._pids else None
        self.killed = 0
        self.removed_copy = 0

    def pids(self) -> set[int]:
        return set(self._pids)

    def windows(self) -> list[WindowInfo]:
        return list(self._windows)

    def exit_code(self) -> int | None:
        return None

    def kill(self) -> None:
        self.killed += 1

    def remove_copy(self) -> None:
        self.removed_copy += 1


def _portable_plan(tmp_path: Path) -> LaunchPlan:
    return LaunchPlan(
        "portable",
        tmp_path / "src",
        "AegisTargetWin.exe",
        tmp_path / "work" / "app" / "AegisTargetWin.exe",
        None,
        "AegisTargetWin",
        None,
    )


def _patch_win32_for_drain(
    monkeypatch: pytest.MonkeyPatch,
    *,
    image_names: dict[int, str] | None = None,
) -> None:
    """Gerçek Win32 çağrısı olmadan `_image_name` ve `_check_hang` yollarını sahteler."""
    names = dict(image_names or {})
    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", True)
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: 0)
    monkeypatch.setattr(driver_mod.win32, "window_info", lambda hwnd: None)
    monkeypatch.setattr(driver_mod.win32, "process_image_name", lambda pid: names.get(pid, ""))


def test_dbwin_log_match_own_foreign_and_log_lines_window(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DBWIN eşleşmelerinde own/tag ayrımı, drain_log_lines temizleme ve 500 satır sınırı."""
    _patch_win32_for_drain(monkeypatch, image_names={101: "AegisTargetWin.exe", 999: "other.exe"})
    capture = _FakeDbwinCapture(
        batches=[
            [
                (101, "AegisLogin login user Agc!x"),
                (999, "yabanci surec Agc!x"),
                (101, "izlenmeyen ama hedef satir"),
                (999, "yabanci normal satir"),
            ]
        ]
    )
    plan = _portable_plan(tmp_path)
    driver = WindowsDriver(
        RunConfig(),
        FakeClock(start=10.0),
        tmp_path,
        allow_unisolated=True,
        dbwin_factory=lambda: capture,  # type: ignore[arg-type,return-value]
    )
    driver.plan = plan
    driver.proc = _FakeProc(pids={101}, plan=plan)  # type: ignore[assignment]
    driver._dbwin = capture  # type: ignore[assignment]
    driver.watch_strings(("Agc!x",))

    events = driver.drain_events()
    assert len(events) == 2
    assert all(ev.type is DeviceEventType.LOG_MATCH for ev in events)

    own_ev, foreign_ev = events
    assert own_ev.pid == 101
    assert own_ev.raw == "AegisLogin login user Agc!x"
    assert own_ev.metadata == {
        "value": "Agc!x",
        "tag": "AegisTargetWin.exe",
        "own": True,
        "channel": "debug_output",
    }
    assert foreign_ev.pid == 999
    assert foreign_ev.raw == "yabanci surec Agc!x"
    assert foreign_ev.metadata == {
        "value": "Agc!x",
        "tag": "other.exe",
        "own": False,
        "channel": "debug_output",
    }

    # Yalnızca hedef sürecin satırları kanıt log penceresine girer; okununca tampon boşalır.
    lines = driver.drain_log_lines()
    assert [line.text for line in lines] == [
        "AegisLogin login user Agc!x",
        "izlenmeyen ama hedef satir",
    ]
    assert driver.drain_log_lines() == []

    # 500'den fazla hedef satırı gelirse yalnızca son 500 satır saklanır.
    capture.batches.append([(101, f"satir-{i}") for i in range(LOG_LINES_KEPT + 25)])
    assert driver.drain_events() == []
    kept = driver.drain_log_lines()
    assert len(kept) == LOG_LINES_KEPT == 500
    assert kept[0].text == "satir-25"
    assert kept[-1].text == f"satir-{LOG_LINES_KEPT + 24}"
    assert driver.drain_log_lines() == []


@pytest.mark.parametrize(
    ("image_now", "own"),
    [("", True), ("AegisTargetWin.exe", True), ("other.exe", False)],
    ids=["kapandi", "hala-kapaniyor", "pid-baskasina-gecti"],
)
def test_line_of_restarted_process_is_still_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, image_now: str, own: bool
) -> None:
    """Uygulama yeniden başlatıldıktan sonra okunan satır eski sürecindir (51891176090: parola satırı
    PRIV-LOG-003 olmuştu). Eski PID'i alan başka program hedef sayılmaz."""
    images = {101: "AegisTargetWin.exe"}
    _patch_win32_for_drain(monkeypatch)
    monkeypatch.setattr(driver_mod.win32, "process_image_name", lambda pid: images.get(pid, ""))
    monkeypatch.setattr(driver_mod.time, "monotonic", lambda: 10.0)
    capture = _FakeDbwinCapture(batches=[[], [(101, "login Agc!x"), (999, "yabanci Agc!x")]])
    reader = _FakeEventLogTextReader(batches=[[], [(1, "CustomSvc", 101, "olay Agc!x", "Agc!x")]])
    plan = _portable_plan(tmp_path)
    driver = WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    driver.plan = plan
    driver.proc = _FakeProc(pids={101}, plan=plan)  # type: ignore[assignment]
    driver._dbwin = capture  # type: ignore[assignment]
    driver._eventlog = reader  # type: ignore[assignment]
    driver.watch_strings(("Agc!x",))
    assert driver.drain_events() == []

    images[101] = image_now
    driver.proc = _FakeProc(pids={202}, plan=plan)  # type: ignore[assignment]
    driver._next_eventlog_text_poll = 0.0

    matches = [(ev.pid, ev.metadata["channel"], ev.metadata["own"]) for ev in driver.drain_events()]
    assert matches == [(101, "debug_output", own), (999, "debug_output", False), (101, "eventlog", own)]
    assert [line.text for line in driver.drain_log_lines()] == (["login Agc!x"] if own else [])


def test_eventlog_log_match_own_pid_provider_name_and_foreign(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Event Log eşleşmelerinde kendi PID'i veya uygulama adını içeren sağlayıcı own=True olur."""
    _patch_win32_for_drain(monkeypatch)
    monkeypatch.setattr(driver_mod.time, "monotonic", lambda: 10.0)

    reader = _FakeEventLogTextReader(
        batches=[
            [
                (1, "CustomSvc", 101, "kendi pid Agc!x", "Agc!x"),
                (2, "aegistargetwin.Audit", 888, "saglayici eslesmesi Agc!x", "Agc!x"),
                (3, "OtherService", 888, "yabanci Agc!x", "Agc!x"),
            ]
        ]
    )
    plan = _portable_plan(tmp_path)
    driver = WindowsDriver(RunConfig(), FakeClock(start=20.0), tmp_path, allow_unisolated=True)
    driver.plan = plan
    driver.proc = _FakeProc(pids={101}, plan=plan)  # type: ignore[assignment]
    driver._eventlog = reader  # type: ignore[assignment]
    driver.watch_strings(("Agc!x",))

    events = driver.drain_events()
    assert len(events) == 3
    assert all(ev.type is DeviceEventType.LOG_MATCH for ev in events)
    assert [(ev.pid, ev.metadata) for ev in events] == [
        (101, {"value": "Agc!x", "tag": "CustomSvc", "own": True, "channel": "eventlog"}),
        (888, {"value": "Agc!x", "tag": "aegistargetwin.Audit", "own": True, "channel": "eventlog"}),
        (888, {"value": "Agc!x", "tag": "OtherService", "own": False, "channel": "eventlog"}),
    ]


def test_eventlog_polling_is_throttled_and_skipped_when_no_values_watched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Event Log metin yoklaması EVENTLOG_TEXT_POLL_S ile sınırlandırılır; izlenen değer yoksa çalışmaz."""
    _patch_win32_for_drain(monkeypatch)
    now = {"t": 10.0}
    monkeypatch.setattr(driver_mod.time, "monotonic", lambda: now["t"])

    reader = _FakeEventLogTextReader()
    plan = _portable_plan(tmp_path)
    driver = WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    driver.plan = plan
    driver.proc = _FakeProc(pids={101}, plan=plan)  # type: ignore[assignment]
    driver._eventlog = reader  # type: ignore[assignment]

    # İzlenen değer yokken poll_text hiç çağrılmaz.
    driver.drain_events()
    now["t"] = 10.0 + EVENTLOG_TEXT_POLL_S + 1.0
    driver.drain_events()
    assert reader.calls == []

    # İzlenen değer varken art arda iki çağrı tek poll_text yapar; aralık geçince yeniden çağrılır.
    driver.watch_strings(("Agc!x",))
    base_t = now["t"]
    driver.drain_events()
    driver.drain_events()
    assert len(reader.calls) == 1

    now["t"] = base_t + EVENTLOG_TEXT_POLL_S - 0.5
    driver.drain_events()
    assert len(reader.calls) == 1

    now["t"] = base_t + EVENTLOG_TEXT_POLL_S
    driver.drain_events()
    assert reader.calls == [("Agc!x",), ("Agc!x",)]


def test_log_match_raw_and_log_lines_are_capped_at_log_line_max(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LOG_MATCH ham metni ve kanıt log satırları LOG_LINE_MAX karakterle sınırlanır."""
    _patch_win32_for_drain(monkeypatch, image_names={101: "AegisTargetWin.exe"})
    monkeypatch.setattr(driver_mod.time, "monotonic", lambda: 10.0)

    long_line = "Agc!x " + ("z" * (LOG_LINE_MAX + 500))
    capture = _FakeDbwinCapture(batches=[[(101, long_line)]])
    reader = _FakeEventLogTextReader(batches=[[(10, "AegisTargetWin", 101, long_line, "Agc!x")]])
    plan = _portable_plan(tmp_path)
    driver = WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    driver.plan = plan
    driver.proc = _FakeProc(pids={101}, plan=plan)  # type: ignore[assignment]
    driver._dbwin = capture  # type: ignore[assignment]
    driver._eventlog = reader  # type: ignore[assignment]
    driver.watch_strings(("Agc!x",))

    events = driver.drain_events()
    assert len(events) == 2
    assert all(len(ev.raw) == LOG_LINE_MAX for ev in events)

    lines = driver.drain_log_lines()
    assert len(lines) == 1
    assert len(lines[0].text) == LOG_LINE_MAX


def test_teardown_calls_dbwin_stop_once(tmp_path: Path) -> None:
    """teardown() DBWIN yakalayıcısını durdurur ve ikinci çağrıda tekrar etmez."""
    capture = _FakeDbwinCapture()
    plan = _portable_plan(tmp_path)
    proc = _FakeProc(pids=set(), windows=[], plan=plan)
    uia = _FakeUia()
    driver = WindowsDriver(
        RunConfig(),
        FakeClock(),
        tmp_path,
        allow_unisolated=True,
        dbwin_factory=lambda: capture,  # type: ignore[arg-type,return-value]
    )
    driver.proc = proc  # type: ignore[assignment]
    driver.uia = uia  # type: ignore[assignment]
    driver._dbwin = capture  # type: ignore[assignment]
    driver._can_manage_process = True

    driver.teardown()
    assert capture.stopped == 1
    assert proc.killed == 1
    assert proc.removed_copy == 1
    assert uia.closed is True

    driver.teardown()
    assert capture.stopped == 1


def test_setup_emits_dbwin_unavailable_notice_when_capture_start_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """setup() sırasında DBWIN yakalayıcı başlatılamazsa dbwin_unavailable bildirimi eklenir."""
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "AegisTargetWin.exe").touch()
    target = TargetSpec(artifact_path=app_dir, platform=Platform.WINDOWS)

    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", False)
    monkeypatch.setattr(driver_mod.win32, "set_dpi_awareness", lambda: True)
    monkeypatch.setattr(driver_mod.AppProcess, "preexisting", lambda self: [])

    capture = _FakeDbwinCapture(
        start_ok=False,
        reason="başka bir hata ayıklama izleyicisi çalışıyor (DBWIN_BUFFER_READY zaten var)",
    )
    driver = WindowsDriver(
        RunConfig(),
        FakeClock(),
        tmp_path / "run",
        allow_unisolated=True,
        uia_factory=lambda timeout: _FakeUia(),  # type: ignore[arg-type,return-value]
        dbwin_factory=lambda: capture,  # type: ignore[arg-type,return-value]
    )
    driver.setup(target, None)

    assert capture.started == 1
    assert driver._dbwin is capture
    notices: list[dict[str, Any]] = driver.drain_notices()
    assert {"name": "dbwin_unavailable", "reason": capture.reason} in notices
