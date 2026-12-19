"""DBWIN (OutputDebugString) kayıt ayrıştırıcısı ve yakalayıcı birim testleri (ADR 0044 §4)."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import pytest

from aegis.drivers.windows import win32
from aegis.drivers.windows.dbwin import (
    BUFFER_SIZE,
    ERROR_ALREADY_EXISTS,
    DebugOutputCapture,
    parse_record,
)


def _encode_record(pid: int, text: bytes) -> bytes:
    """Testler için 4 bayt PID + ham metin biçiminde DBWIN kaydı oluşturur."""
    return pid.to_bytes(4, "little") + text


def _wait_until(predicate: Callable[[], bool], timeout_s: float = 2.0) -> bool:
    """Koşul sağlanana kadar kısa aralıklarla bekler (testin asılı kalmasını önler)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


class FakeDbwinApi:
    """Win32 DBWIN API çağrılarını kaydeden ve kuyruktaki sahte kayıtları sunan taklit."""

    def __init__(
        self,
        *,
        event_errors: dict[str, tuple[Any, int]] | None = None,
        mapping_result: tuple[Any, int] | None = None,
        map_view_result: Any = 201,
        raise_on_event: dict[str, Exception] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._event_errors = dict(event_errors or {})
        self._mapping_result = mapping_result
        self._map_view_result = map_view_result
        self._raise_on_event = dict(raise_on_event or {})
        self._next_handle = 100
        self._pending: deque[bytes] = deque()
        self._current = b""
        self.ready_handle: Any = None
        self.data_handle: Any = None
        self.mapping_handle: Any = None
        self.view_handle: Any = None
        self.calls: list[tuple[str, Any]] = []
        self.closed: list[Any] = []
        self.unmapped: list[Any] = []
        self.ready_signaled = threading.Event()

    def push(self, record: bytes) -> None:
        with self._lock:
            self._pending.append(record)

    def snapshot_calls(self) -> list[tuple[str, Any]]:
        with self._lock:
            return list(self.calls)

    def create_event(self, name: str) -> tuple[Any, int]:
        with self._lock:
            self.calls.append(("create_event", name))
            if name in self._raise_on_event:
                raise self._raise_on_event[name]
            if name in self._event_errors:
                handle, error = self._event_errors[name]
            else:
                self._next_handle += 1
                handle, error = self._next_handle, 0
            if name == "DBWIN_BUFFER_READY":
                self.ready_handle = handle
            elif name == "DBWIN_DATA_READY":
                self.data_handle = handle
            return handle, error

    def create_mapping(self, name: str, size: int) -> tuple[Any, int]:
        with self._lock:
            self.calls.append(("create_mapping", (name, size)))
            if self._mapping_result is not None:
                handle, error = self._mapping_result
            else:
                self._next_handle += 1
                handle, error = self._next_handle, 0
            self.mapping_handle = handle
            return handle, error

    def map_view(self, handle: Any, size: int) -> Any:
        with self._lock:
            self.calls.append(("map_view", (handle, size)))
            self.view_handle = self._map_view_result
            return self._map_view_result

    def set_event(self, handle: Any) -> None:
        with self._lock:
            self.calls.append(("set_event", handle))
            if handle == self.ready_handle:
                self.ready_signaled.set()

    def wait(self, handle: Any, timeout_ms: int) -> bool:
        del timeout_ms
        with self._lock:
            self.calls.append(("wait", handle))
            if self._pending:
                self._current = self._pending.popleft()
                return True
        time.sleep(0.005)
        return False

    def read_view(self, view: Any, size: int) -> bytes:
        with self._lock:
            self.calls.append(("read_view", (view, size)))
            return self._current

    def unmap_view(self, view: Any) -> None:
        with self._lock:
            self.calls.append(("unmap_view", view))
            self.unmapped.append(view)

    def close_handle(self, handle: Any) -> None:
        with self._lock:
            self.calls.append(("close_handle", handle))
            self.closed.append(handle)


def test_parse_record_ansi_crlf_empty_short_overflow_and_missing_nul() -> None:
    """parse_record PID, ANSI metin, CRLF kırpma, kısa kayıt, 4096 bayt sınırı ve eksik NUL'u işler."""
    assert parse_record(_encode_record(42, b"hello\0ignored")) == (42, "hello")
    assert parse_record(_encode_record(15, b"satir sonu\r\n\0fazla")) == (15, "satir sonu")
    assert parse_record(_encode_record(16, b"yalniz lf\n\0")) == (16, "yalniz lf")
    assert parse_record(_encode_record(7, b"")) == (7, "")
    assert parse_record(_encode_record(8, b"\0gizli")) == (8, "")
    assert parse_record(b"") == (0, "")
    assert parse_record(b"\x01\x02") == (0, "")
    assert parse_record(b"\x01\x02\x03") == (0, "")

    # 4096 baytlık tamponun ilk 4 baytı PID, kalan 4092 baytı metindir.
    pid, text = parse_record(_encode_record(99, b"A" * 5000))
    assert pid == 99
    assert len(text) == BUFFER_SIZE - 4
    assert text == "A" * (BUFFER_SIZE - 4)

    # NUL sonlandırıcı olmadan gelen kayıt da güvenli şekilde ayrıştırılır.
    assert parse_record(_encode_record(12, b"nul olmadan metin")) == (12, "nul olmadan metin")


def test_capture_starts_signals_ready_drains_in_order_and_stops_cleanly() -> None:
    """Başlatma, BUFFER_READY sinyali, sıralı drain() ve idempotent stop() yaşam döngüsü."""
    api = FakeDbwinApi()
    capture = DebugOutputCapture(api=api)

    assert capture.start() is True
    try:
        assert capture.running is True
        assert api.ready_signaled.wait(timeout=2.0)

        # Okuyucu iş parçacığı ilk olarak DBWIN_BUFFER_READY olayını işaretler.
        calls_after_ready = api.snapshot_calls()
        map_idx = next(i for i, (op, _) in enumerate(calls_after_ready) if op == "map_view")
        assert calls_after_ready[map_idx + 1] == ("set_event", api.ready_handle)

        api.push(_encode_record(101, b"ilk kayit\r\n\0sonrasi"))
        api.push(_encode_record(202, b"ikinci kayit\0"))
        assert _wait_until(lambda: capture._records.qsize() == 2)

        assert capture.drain() == [(101, "ilk kayit"), (202, "ikinci kayit")]
        assert capture.drain() == []
    finally:
        capture.stop()

    assert capture.running is False
    assert capture._thread is None
    assert api.unmapped == [api.view_handle]
    assert len(api.closed) == 3
    assert set(api.closed) == {api.ready_handle, api.data_handle, api.mapping_handle}

    # İkinci stop() çağrısı ek bir Win32 çağrısı yapmamalı.
    calls_before = api.snapshot_calls()
    closed_before = list(api.closed)
    unmapped_before = list(api.unmapped)
    capture.stop()
    assert api.snapshot_calls() == calls_before
    assert api.closed == closed_before
    assert api.unmapped == unmapped_before


def test_capture_fails_when_buffer_ready_already_exists() -> None:
    """DBWIN_BUFFER_READY zaten varsa (183) başka izleyici bildirilir, tutamaç kapanır ve thread açılmaz."""
    api = FakeDbwinApi(event_errors={"DBWIN_BUFFER_READY": (501, ERROR_ALREADY_EXISTS)})
    capture = DebugOutputCapture(api=api)

    assert capture.start() is False
    assert "başka bir hata ayıklama izleyicisi" in capture.reason
    assert "DBWIN_BUFFER_READY" in capture.reason
    assert api.closed == [501]
    assert api.unmapped == []
    assert capture.running is False
    assert capture._thread is None


def test_capture_fails_when_buffer_mapping_already_exists() -> None:
    """DBWIN_BUFFER eşlemesi zaten varsa (183) bütün açılan tutamaçlar kapatılır ve thread açılmaz."""
    api = FakeDbwinApi(mapping_result=(601, ERROR_ALREADY_EXISTS))
    capture = DebugOutputCapture(api=api)

    assert capture.start() is False
    assert "başka bir hata ayıklama izleyicisi" in capture.reason
    assert "DBWIN_BUFFER" in capture.reason
    assert len(api.closed) == 3
    assert set(api.closed) == {api.ready_handle, api.data_handle, 601}
    assert api.unmapped == []
    assert capture.running is False
    assert capture._thread is None


@pytest.mark.parametrize("event_name", ["DBWIN_BUFFER_READY", "DBWIN_DATA_READY"])
def test_capture_fails_on_null_handle_with_win32_error_5(event_name: str) -> None:
    """Boş tutamaç ve Win32 hata 5 durumunda neden bildirilir, önceki tutamaçlar sızmaz."""
    api = FakeDbwinApi(event_errors={event_name: (None, 5)})
    capture = DebugOutputCapture(api=api)

    assert capture.start() is False
    assert "Win32 hata 5" in capture.reason
    expected_closed = [] if event_name == "DBWIN_BUFFER_READY" else [api.ready_handle]
    assert api.closed == expected_closed
    assert capture.running is False


def test_capture_fails_when_map_view_returns_none() -> None:
    """MapViewOfFile başarısız (None) olduğunda üç tutamaç da kapatılır."""
    api = FakeDbwinApi(map_view_result=None)
    capture = DebugOutputCapture(api=api)

    assert capture.start() is False
    assert capture.reason
    assert len(api.closed) == 3
    assert set(api.closed) == {api.ready_handle, api.data_handle, api.mapping_handle}
    assert api.unmapped == []
    assert capture.running is False


def test_capture_queue_overflow_keeps_latest_records_and_counts_dropped() -> None:
    """Kuyruk dolduğunda en eski kayıtlar düşer; son iki kayıt ve dropped sayacı doğru kalır."""
    api = FakeDbwinApi()
    capture = DebugOutputCapture(api=api, max_records=2)

    assert capture.start() is True
    try:
        assert api.ready_signaled.wait(timeout=2.0)
        for idx in range(1, 6):
            api.push(_encode_record(idx, f"satir-{idx}\0".encode("ascii")))

        assert _wait_until(lambda: capture.dropped == 3 and capture._records.qsize() == 2)
        assert capture.drain() == [(4, "satir-4"), (5, "satir-5")]
        assert capture.dropped == 3
    finally:
        capture.stop()


def test_capture_handles_exception_from_create_event_without_leaking_handles() -> None:
    """create_event istisna fırlatırsa yakalanır, tür reason'a yazılır ve önceki tutamaç kapatılır."""
    api = FakeDbwinApi(raise_on_event={"DBWIN_DATA_READY": RuntimeError("olay hatası")})
    capture = DebugOutputCapture(api=api)

    assert capture.start() is False
    assert "RuntimeError" in capture.reason
    assert api.closed == [api.ready_handle]
    assert capture.running is False
    assert capture._thread is None


def test_capture_without_api_fails_gracefully_on_non_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows dışı ortamda sahte API verilmezse start() False döner ve reason doldurulur."""
    monkeypatch.setattr(win32, "IS_WINDOWS", False)
    capture = DebugOutputCapture()

    assert capture.start() is False
    assert capture.reason
    assert capture.running is False
