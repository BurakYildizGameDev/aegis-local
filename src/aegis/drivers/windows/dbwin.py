"""`OutputDebugString` yakalayıcısı (DBWIN) — ADR 0044 §4.

Oturumdaki `DBWIN_BUFFER` paylaşılan belleği (4096 bayt: 4 bayt PID + ANSI metin) ile
`DBWIN_BUFFER_READY` / `DBWIN_DATA_READY` olayları üzerinden çalışan standart hata ayıklama izleyicisi
protokolü. Nesneler zaten varsa başka bir izleyici (DebugView, hata ayıklayıcı) çalışıyordur: yakalama
açılmaz, neden bildirilir.
"""

from __future__ import annotations

import ctypes
import queue
import threading
from contextlib import suppress
from typing import Any, Protocol

from aegis.drivers.windows import win32

ERROR_ALREADY_EXISTS = 183
BUFFER_SIZE = 4096
MAX_RECORDS = 1000
_WAIT_MS = 250
_PAGE_READWRITE = 0x04
_FILE_MAP_READ = 0x0004
_WAIT_OBJECT_0 = 0
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1)


def parse_record(record: bytes) -> tuple[int, str]:
    """DBWIN kaydını (4 bayt PID + NUL ile biten ANSI metin) ayrıştırır; kısa kayıtta `(0, "")`."""
    if len(record) < 4:
        return 0, ""
    pid = int.from_bytes(record[:4], "little")
    raw = record[4:BUFFER_SIZE].split(b"\0", 1)[0]
    return pid, raw.decode("mbcs" if win32.IS_WINDOWS else "latin-1", errors="replace").rstrip("\r\n")


class DbwinApi(Protocol):
    """Yakalayıcının kullandığı Win32 katmanı; testlerde sahtesi verilir."""

    def create_event(self, name: str) -> tuple[Any, int]: ...  # (tutamaç, GetLastError)

    def create_mapping(self, name: str, size: int) -> tuple[Any, int]: ...

    def map_view(self, handle: Any, size: int) -> Any: ...

    def set_event(self, handle: Any) -> None: ...

    def wait(self, handle: Any, timeout_ms: int) -> bool: ...

    def read_view(self, view: Any, size: int) -> bytes: ...

    def unmap_view(self, view: Any) -> None: ...

    def close_handle(self, handle: Any) -> None: ...


class _Win32Dbwin:
    """Gerçek kernel32 katmanı (yalnızca Windows'ta oluşturulur)."""

    def __init__(self) -> None:
        win32.require_windows("DBWIN yakalama yalnızca Windows'ta")
        windll = getattr(ctypes, "WinDLL")  # noqa: B009 — Linux tip denetiminde ctypes.WinDLL yok
        k = windll("kernel32", use_last_error=True)
        k.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
        k.CreateEventW.restype = ctypes.c_void_p
        k.CreateFileMappingW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_wchar_p,
        ]
        k.CreateFileMappingW.restype = ctypes.c_void_p
        k.MapViewOfFile.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_size_t,
        ]
        k.MapViewOfFile.restype = ctypes.c_void_p
        k.SetEvent.argtypes = [ctypes.c_void_p]
        k.SetEvent.restype = ctypes.c_int
        k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k.WaitForSingleObject.restype = ctypes.c_uint32
        k.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        k.UnmapViewOfFile.restype = ctypes.c_int
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        k.CloseHandle.restype = ctypes.c_int
        self._k = k

    @staticmethod
    def _last_error() -> int:
        getter = getattr(ctypes, "get_last_error", None)
        return int(getter()) if getter is not None else 0

    def create_event(self, name: str) -> tuple[Any, int]:
        handle = self._k.CreateEventW(None, 0, 0, name)  # otomatik sıfırlanan, başlangıçta kapalı
        return handle, self._last_error()

    def create_mapping(self, name: str, size: int) -> tuple[Any, int]:
        handle = self._k.CreateFileMappingW(_INVALID_HANDLE_VALUE, None, _PAGE_READWRITE, 0, size, name)
        return handle, self._last_error()

    def map_view(self, handle: Any, size: int) -> Any:
        return self._k.MapViewOfFile(handle, _FILE_MAP_READ, 0, 0, size)

    def set_event(self, handle: Any) -> None:
        self._k.SetEvent(handle)

    def wait(self, handle: Any, timeout_ms: int) -> bool:
        return int(self._k.WaitForSingleObject(handle, timeout_ms)) == _WAIT_OBJECT_0

    def read_view(self, view: Any, size: int) -> bytes:
        return ctypes.string_at(view, size)

    def unmap_view(self, view: Any) -> None:
        self._k.UnmapViewOfFile(view)

    def close_handle(self, handle: Any) -> None:
        self._k.CloseHandle(handle)


class DebugOutputCapture:
    """Arka plan iş parçacığıyla `OutputDebugString` kayıtlarını sınırlı bir kuyruğa toplar."""

    def __init__(self, *, api: DbwinApi | None = None, max_records: int = MAX_RECORDS) -> None:
        self._api = api
        self._records: queue.Queue[tuple[int, str]] = queue.Queue(maxsize=max(1, max_records))
        self.dropped = 0
        self.reason = ""
        self._handles: list[Any] = []
        self._ready: Any = None
        self._data: Any = None
        self._view: Any = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        """Yakalamayı açar; açılamazsa `reason` doldurulur ve False döner (koşu sürer)."""
        if self.running:
            return True
        try:
            api = self._api if self._api is not None else _Win32Dbwin()
        except Exception as exc:
            self.reason = f"{type(exc).__name__}: {exc}"[:300]
            return False
        self._api = api
        try:
            for name, is_mapping in (
                ("DBWIN_BUFFER_READY", False),
                ("DBWIN_DATA_READY", False),
                ("DBWIN_BUFFER", True),
            ):
                handle, error = (
                    api.create_mapping(name, BUFFER_SIZE) if is_mapping else api.create_event(name)
                )
                if handle:
                    self._handles.append(handle)
                if error == ERROR_ALREADY_EXISTS:
                    self.reason = f"başka bir hata ayıklama izleyicisi çalışıyor ({name} zaten var)"
                    self._close()
                    return False
                if not handle:
                    self.reason = f"{name} oluşturulamadı (Win32 hata {error})"
                    self._close()
                    return False
            self._ready, self._data, mapping = self._handles
            self._view = api.map_view(mapping, BUFFER_SIZE)
            if not self._view:
                self.reason = "DBWIN_BUFFER belleğe eşlenemedi"
                self._close()
                return False
        except Exception as exc:
            self.reason = f"{type(exc).__name__}: {exc}"[:300]
            self._close()
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._read_loop, args=(api,), daemon=True, name="aegis-dbwin")
        self._thread.start()
        return True

    def _read_loop(self, api: DbwinApi) -> None:
        api.set_event(self._ready)
        while not self._stop.is_set():
            if not api.wait(self._data, _WAIT_MS):
                continue
            if self._stop.is_set():
                break
            record = parse_record(api.read_view(self._view, BUFFER_SIZE))
            api.set_event(self._ready)  # yazan süreç beklemesin: kuyruğa koymadan önce serbest bırak
            self._put(record)

    def _put(self, record: tuple[int, str]) -> None:
        try:
            self._records.put_nowait(record)
        except queue.Full:
            with suppress(queue.Empty):
                self._records.get_nowait()  # en eskisi düşer
            self.dropped += 1
            with suppress(queue.Full):
                self._records.put_nowait(record)

    def drain(self) -> list[tuple[int, str]]:
        out: list[tuple[int, str]] = []
        while True:
            try:
                out.append(self._records.get_nowait())
            except queue.Empty:
                return out

    def stop(self) -> None:
        """İş parçacığını durdurur ve bütün tutamaçları kapatır; tekrar çağrılabilir."""
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and self._api is not None and self._data:
            with suppress(Exception):
                self._api.set_event(self._data)  # beklemeyi hemen uyandır
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._close()

    def _close(self) -> None:
        api = self._api
        if api is not None and self._view:
            with suppress(Exception):
                api.unmap_view(self._view)
        self._view = None
        if api is not None:
            for handle in self._handles:
                with suppress(Exception):
                    api.close_handle(handle)
        self._handles.clear()
        self._ready = self._data = None
