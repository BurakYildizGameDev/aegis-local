"""eventlog.py XML ayrıştırıcı birim testleri (gerçek CI Event Log fixture'ları ile)."""

from __future__ import annotations

from pathlib import Path

from aegis.drivers.windows.eventlog import extract_dotnet_exception, parse_events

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
