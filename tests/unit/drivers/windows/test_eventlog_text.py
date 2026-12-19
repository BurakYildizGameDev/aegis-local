"""EventLogReader.poll_text için Windows Event Log metin taraması birim testleri (ADR 0044 §4)."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from typing import Any

import pytest

from aegis.drivers.windows import win32
from aegis.drivers.windows.eventlog import TEXT_POLL_BATCH, EventLogReader


def _event_xml(
    *,
    record_id: int | None,
    provider: str = "AegisTargetWin",
    pid: int | None = 4321,
    data_items: Sequence[str] | None = (),
    user_data: str | None = None,
) -> str:
    """`wevtutil /f:xml` biçiminde örnek bir Application olayı üretir."""
    rec_tag = f"<EventRecordID>{record_id}</EventRecordID>" if record_id is not None else ""
    exec_tag = f"<Execution ProcessID='{pid}' ThreadID='1'/>" if pid is not None else ""
    if data_items is not None:
        inner = "".join(f"<Data>{item}</Data>" for item in data_items)
        body = f"<EventData>{inner}</EventData>"
    elif user_data is not None:
        body = f"<UserData><Info>{user_data}</Info></UserData>"
    else:
        body = ""
    return (
        "<Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'>"
        f"<System><Provider Name='{provider}'/><EventID>100</EventID>"
        f"<TimeCreated SystemTime='2026-12-19T12:00:00Z'/>{rec_tag}{exec_tag}</System>"
        f"{body}</Event>"
    )


def test_poll_text_case_insensitive_matches_and_cursor_advancement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Eşleşme büyük/küçük harf duyarsızdır; değer başına bir demet döner ve imleç ilerler."""
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    calls: list[tuple[list[str], dict[str, Any]]] = []

    init_xml = _event_xml(record_id=100, provider="InitSource", data_items=("hazir",))
    batch_1 = (
        "\ufeff<?xml version='1.0' encoding='utf-8'?>"
        + _event_xml(
            record_id=105,
            provider="AegisTargetWin",
            pid=4321,
            data_items=("login user=agc-demo-0001 pwd=AGC!PASS-0002", "ek satir"),
        )
        + _event_xml(
            record_id=112,
            provider="OtherApp",
            pid=9000,
            data_items=("eslesmeyen kayit",),
        )
    )
    batch_2 = _event_xml(
        record_id=120,
        provider="AegisTargetWin",
        pid=4321,
        data_items=("yeni oturum agc!pass-0002",),
    )
    responses = [init_xml, batch_1, batch_2]

    def fake_runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0, stdout=responses.pop(0), stderr="")

    reader = EventLogReader(runner=fake_runner)
    assert reader.initialize() == 100

    first = reader.poll_text(["Agc-Demo-0001", "Agc!Pass-0002", "Bulunmayan", "Agc-Demo-0001"])
    expected_text = "login user=agc-demo-0001 pwd=AGC!PASS-0002\nek satir"
    assert first == [
        (105, "AegisTargetWin", 4321, expected_text, "Agc-Demo-0001"),
        (105, "AegisTargetWin", 4321, expected_text, "Agc!Pass-0002"),
    ]

    cmd1, kw1 = calls[1]
    assert "/q:*[System[EventRecordID>100]]" in cmd1
    assert "/uni:true" in cmd1
    assert f"/c:{TEXT_POLL_BATCH}" in cmd1
    assert "/c:200" in cmd1
    assert kw1["shell"] is False
    assert kw1["encoding"] == "utf-16"

    # İmleç eşleşmeyen ama daha yüksek kayıt numarasına (112) ilerlemiş olmalı.
    second = reader.poll_text(["Agc!Pass-0002"])
    assert second == [(120, "AegisTargetWin", 4321, "yeni oturum agc!pass-0002", "Agc!Pass-0002")]
    cmd2, _ = calls[2]
    assert "/q:*[System[EventRecordID>112]]" in cmd2


def test_poll_text_empty_values_and_non_windows_do_not_invoke_runner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Boş değer listesinde veya Windows dışı ortamda runner hiç çağrılmaz."""
    calls: list[list[str]] = []

    def fake_runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        del kwargs
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    reader = EventLogReader(runner=fake_runner)
    assert reader.poll_text(()) == []
    assert reader.poll_text(("", "")) == []
    assert calls == []

    monkeypatch.setattr(win32, "IS_WINDOWS", False)
    assert reader.poll_text(("Agc!secret",)) == []
    assert calls == []


@pytest.mark.parametrize("failure_mode", ["nonzero_rc", "timeout", "oserror", "broken_xml"])
def test_poll_text_errors_return_empty_and_preserve_cursor(
    monkeypatch: pytest.MonkeyPatch,
    failure_mode: str,
) -> None:
    """Sıfır dışı dönüş, zaman aşımı, OSError ve bozuk XML imleci ilerletmeden [] döner."""
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    seen_queries: list[str] = []
    stage = {"step": 0}

    init_xml = _event_xml(record_id=50, data_items=("baslangic",))
    ok_xml = _event_xml(record_id=55, provider="Demo", pid=77, data_items=("Agc!x",))

    def fake_runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        del kwargs
        stage["step"] += 1
        if stage["step"] == 1:
            return subprocess.CompletedProcess(cmd, 0, stdout=init_xml, stderr="")
        query_arg = next((arg for arg in cmd if arg.startswith("/q:")), "")
        seen_queries.append(query_arg)
        if stage["step"] == 2:
            if failure_mode == "nonzero_rc":
                return subprocess.CompletedProcess(cmd, 1, stdout=ok_xml, stderr="erisim hatasi")
            if failure_mode == "timeout":
                raise subprocess.TimeoutExpired(cmd, 5.0)
            if failure_mode == "oserror":
                raise OSError("wevtutil bulunamadi")
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout="<Event><System><EventRecordID>999</EventRecordID><broken",
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 0, stdout=ok_xml, stderr="")

    reader = EventLogReader(runner=fake_runner)
    assert reader.initialize() == 50

    assert reader.poll_text(("Agc!x",)) == []
    # Sonraki çağrı hâlâ 50 imlecinden sorgulamalı; hata imleci kıpırdatmamış olmalı.
    res = reader.poll_text(("Agc!x",))
    assert seen_queries == [
        "/q:*[System[EventRecordID>50]]",
        "/q:*[System[EventRecordID>50]]",
    ]
    assert res == [(55, "Demo", 77, "Agc!x", "Agc!x")]


def test_poll_text_skips_events_without_event_data_or_record_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """EventData veya EventRecordID içermeyen kayıtlar atlanır, geçerli kayıtlar döner."""
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    xml = (
        _event_xml(record_id=201, provider="LoadPerf", pid=11, data_items=None, user_data="Agc!secret")
        + _event_xml(record_id=None, provider="BrokenRec", pid=22, data_items=("Agc!secret",))
        + _event_xml(record_id=202, provider="AegisTargetWin", pid=None, data_items=("Agc!secret",))
    )

    reader = EventLogReader(
        runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=xml, stderr="")
    )
    assert reader.poll_text(("Agc!secret",)) == [(202, "AegisTargetWin", None, "Agc!secret", "Agc!secret")]
