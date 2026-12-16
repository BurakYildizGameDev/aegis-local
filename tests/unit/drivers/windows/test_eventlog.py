"""eventlog.py XML ayrıştırıcı birim testleri (gerçek CI Event Log fixture'ları ile)."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from aegis.drivers.windows import win32
from aegis.drivers.windows.eventlog import (
    EventLogReader,
    EventLogUnavailable,
    extract_dotnet_exception,
    parse_events,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "windows" / "eventlog"


def test_parse_real_application_events_fixture() -> None:
    xml = (FIXTURES / "application_events.xml").read_text(encoding="utf-8")
    events = parse_events(xml)
    # LoadPerf (1000, UserData) atlanır; 1 adet 1026 + 3 adet Application Error 1000 döner.
    assert [(e.record_id, e.event_id) for e in events] == [
        (3940, 1026),
        (3941, 1000),
        (3942, 1000),
        (3943, 1000),
    ]

    ev_1026 = events[0]
    assert ev_1026.provider == ".NET Runtime"
    assert ev_1026.app_name == "AegisTargetWin.exe"
    assert ev_1026.pid == 8228
    assert "title too long" in ev_1026.text
    assert extract_dotnet_exception(ev_1026.text) == "System.ArgumentException"

    ev_clr_1000 = events[1]
    assert ev_clr_1000.provider == "Application Error"
    assert ev_clr_1000.app_name == "AegisTargetWin.exe"
    assert ev_clr_1000.module == "KERNELBASE.dll"
    assert ev_clr_1000.exception_code == "0xE0434352"
    assert ev_clr_1000.offset == "00000000000c7d9a"
    assert ev_clr_1000.pid == 0x2024
    assert ev_clr_1000.app_path.endswith("AegisTargetWin.exe")

    ev_buf = events[2]
    assert ev_buf.app_name == "AegisTargetNative.exe"
    assert ev_buf.module == "AegisTargetNative.exe"
    assert ev_buf.exception_code == "0xC0000409"
    assert ev_buf.pid == 0x20A4

    ev_stk = events[3]
    assert ev_stk.exception_code == "0xC00000FD"
    assert ev_stk.pid == 0x209C


def test_parse_single_fixtures_and_bom_tolerance() -> None:
    raw_1026 = "\ufeff<?xml version='1.0' encoding='utf-8'?>" + (FIXTURES / "event_1026.xml").read_text(
        encoding="utf-8"
    )
    events = parse_events(raw_1026)
    assert len(events) == 1
    assert events[0].event_id == 1026
    assert "AegisTargetWin.EditorForm.Save()" in events[0].text

    events_1000 = parse_events((FIXTURES / "event_1000.xml").read_text(encoding="utf-8"))
    assert len(events_1000) == 3
    assert all(e.event_id == 1000 and e.provider == "Application Error" for e in events_1000)


def test_parse_1002_and_edge_cases() -> None:
    assert parse_events("") == []
    assert parse_events("   \n ") == []
    assert parse_events("<Event><broken") == []

    hang_xml = """<Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'>
      <System>
        <Provider Name='Application Hang'/>
        <EventID>1002</EventID>
        <TimeCreated SystemTime='2026-12-16T16:00:00Z'/>
        <EventRecordID>5001</EventRecordID>
      </System>
      <EventData>
        <Data Name='AppName'>AegisTargetWin.exe</Data>
        <Data Name='AppVersion'>1.0.0.0</Data>
        <Data Name='ProcessId'>0x1234</Data>
        <Data Name='AppPath'>C:\\app\\AegisTargetWin.exe</Data>
      </EventData>
    </Event>"""
    hang = parse_events(hang_xml)
    assert len(hang) == 1
    assert hang[0].event_id == 1002
    assert hang[0].app_name == "AegisTargetWin.exe"
    assert hang[0].pid == 0x1234
    assert hang[0].app_path.endswith("AegisTargetWin.exe")

    # Alakasız sağlayıcılardan gelen EventID 1026 ve 1002 kayıtları elenir.
    foreign_xml = """<Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'>
      <System>
        <Provider Name='MsiInstaller'/><EventID>1026</EventID><EventRecordID>5002</EventRecordID>
      </System>
      <EventData><Data>unrelated 1026</Data></EventData>
    </Event><Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'>
      <System>
        <Provider Name='ESENT'/><EventID>1002</EventID><EventRecordID>5003</EventRecordID>
      </System>
      <EventData><Data Name='AppName'>other.exe</Data></EventData>
    </Event>"""
    assert parse_events(foreign_xml) == []


def test_event_log_reader_cursor_poll_and_filtering(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []
    other_xml = """<Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'>
      <System><Provider Name='Other'/><EventID>4096</EventID><EventRecordID>3939</EventRecordID></System>
    </Event>"""
    sample_xml = (FIXTURES / "application_events.xml").read_text(encoding="utf-8")

    def fake_runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((cmd, kwargs))
        if "/rd:true" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=other_xml, stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=sample_xml, stderr="")

    monkeypatch.setattr(win32, "IS_WINDOWS", False)
    reader_linux = EventLogReader(runner=fake_runner)
    assert reader_linux.initialize() == 0
    assert reader_linux.poll(exe_names=["AegisTargetWin.exe"]) == []
    assert calls == []

    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    reader = EventLogReader(timeout_s=5.0, runner=fake_runner)
    assert reader.initialize() == 3939
    reader._started_at = datetime(2026, 12, 16, 16, 33, 39, tzinfo=UTC)
    assert reader.cursor == 3939
    assert calls[-1][1]["shell"] is False
    assert calls[-1][1]["timeout"] == 5.0

    # PIDs verilince yalnızca o PID'ler (8228 == 0x2024) döner, diğer native olaylar elenir.
    matched = reader.poll(exe_names=["AegisTargetWin"], pids={0x2024})
    assert [(e.record_id, e.event_id) for e in matched] == [(3940, 1026), (3941, 1000)]
    assert "EventRecordID>3939" in calls[-1][0][3]
    assert reader.cursor == 3943

    # pid=None olan 1026 benzeri olayda exe adı (uzantısız veya uzantılı) eşleşmesi kullanılır.
    no_pid_1026 = """<Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'>
      <System>
        <Provider Name='.NET Runtime'/><EventID>1026</EventID>
        <TimeCreated SystemTime='2026-12-16T16:33:40Z'/><EventRecordID>3950</EventRecordID>
      </System>
      <EventData><Data>Application: AegisTargetWin.exe\nException Info: System.Exception</Data></EventData>
    </Event>"""
    reader2 = EventLogReader(
        runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=no_pid_1026, stderr="")
    )
    reader2._started_at = datetime(2026, 12, 16, 16, 33, 39, tzinfo=UTC)
    res2 = reader2.poll(exe_names=["AegisTargetWin"], pids={99999})
    assert len(res2) == 1
    assert res2[0].record_id == 3950
    assert reader2.poll(exe_names=["OtherApp.exe"], pids={99999}) == []


def test_event_log_reader_error_and_timeout_tolerance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(win32, "IS_WINDOWS", True)

    def raise_timeout(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        del args, kwargs
        raise subprocess.TimeoutExpired("wevtutil", 5.0)

    r_to = EventLogReader(runner=raise_timeout)
    with pytest.raises(EventLogUnavailable):
        r_to.initialize()
    assert r_to.poll(exe_names=["a.exe"]) == []

    def raise_os(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        del args, kwargs
        raise OSError("wevtutil yok")

    r_os = EventLogReader(runner=raise_os)
    with pytest.raises(EventLogUnavailable):
        r_os.initialize()
    assert r_os.poll(exe_names=["a.exe"]) == []

    r_rc = EventLogReader(
        runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="err")
    )
    with pytest.raises(EventLogUnavailable):
        r_rc.initialize()
    assert r_rc.poll(exe_names=["a.exe"]) == []


def test_event_log_empty_is_valid_and_old_records_are_filtered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    empty = EventLogReader(runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="", stderr=""))
    assert empty.initialize() == 0

    old_xml = """<Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'>
      <System><Provider Name='Application Error'/><EventID>1000</EventID>
      <TimeCreated SystemTime='2026-12-01T00:00:00Z'/><EventRecordID>1</EventRecordID></System>
      <EventData><Data Name='AppName'>a.exe</Data><Data Name='ExceptionCode'>c0000005</Data></EventData>
    </Event>"""
    reader = EventLogReader(
        runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=old_xml, stderr="")
    )
    reader.initialize()
    reader._started_at = datetime(2026, 12, 16, tzinfo=UTC)
    assert reader.poll(exe_names=["a.exe"]) == []


def test_reader_requests_lossless_utf16_output(monkeypatch: pytest.MonkeyPatch) -> None:
    # Düz wevtutil çıktısı ANSI best-fit ile Türkçe harfleri bozar (koşu 49894324206); /uni:true UTF-16 verir.
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    calls: list[tuple[list[str], dict[str, Any]]] = []
    sample = (FIXTURES / "event_1026.xml").read_text(encoding="utf-8")
    encoded = ("\ufeff" + sample).encode("utf-16-le")

    def fake_runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((cmd, kwargs))
        # Gerçek subprocess gibi: baytlar verilen kodlamayla çözülür (BOM tüketilir).
        return subprocess.CompletedProcess(cmd, 0, stdout=encoded.decode(kwargs["encoding"]), stderr="")

    reader = EventLogReader(runner=fake_runner)
    assert reader.initialize() > 0
    reader.poll()
    assert len(calls) == 2
    for cmd, kwargs in calls:
        assert "/uni:true" in cmd
        assert kwargs["encoding"] == "utf-16"
        assert kwargs["shell"] is False
