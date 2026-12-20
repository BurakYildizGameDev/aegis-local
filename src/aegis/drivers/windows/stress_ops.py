"""Windows stres komutları (`ActionType.SYSTEM`) — ADR 0046 §4.

Bütün Windows çağrıları `StressApi` üzerinden yapılır; testler sahte API kullanır. Tema değeri kayıt
defterine guard'lı yazılmalıdır: bunu sürücünün verdiği `ThemeSetter` yapar (guard'ın genel bir değer
yazıcısı olmadığı için tema işlemi guard'a doğrudan erişmez).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from aegis.core.clock import Clock
from aegis.core.config import WindowsStressConfig
from aegis.drivers.windows.wer import WindowsRegistryGuard

# Pano metin içerdiğinde Windows bu biçimleri kendiliğinden ekler: CF_TEXT, CF_OEMTEXT, CF_UNICODETEXT,
# CF_LOCALE. Yalnız bunlar varsa pano metin olarak kaydedilip geri yüklenebilir.
TEXT_CLIPBOARD_FORMATS = frozenset({1, 7, 13, 16})


class StressApi(Protocol):
    def show_window(self, hwnd: int, cmd: Literal["min", "max", "restore"]) -> None: ...
    def set_window_rect(self, hwnd: int, x: int, y: int, w: int, h: int) -> bool: ...
    def window_rect(self, hwnd: int) -> tuple[int, int, int, int] | None: ...
    def work_area(self, hwnd: int) -> tuple[int, int, int, int]: ...
    def window_dpi(self, hwnd: int) -> int: ...
    def post_dpi_changed(self, hwnd: int, dpi: int, rect: tuple[int, int, int, int]) -> bool: ...
    def broadcast_setting_change(self, area: str, timeout_ms: int) -> None: ...
    def clipboard_text(self) -> str | None: ...
    def clipboard_formats(self) -> list[int]: ...
    def set_clipboard_text(self, text: str) -> bool: ...
    def restore_clipboard(self, text: str | None, formats: list[int]) -> bool: ...
    def send_ctrl_v(self, hwnd: int) -> bool: ...
    def process_memory_bytes(self, pid: int) -> int | None: ...
    def create_job(self) -> int: ...
    def assign_job(self, job: int, pid: int) -> bool: ...
    def set_job_memory_limit(self, job: int, limit_bytes: int | None) -> bool: ...
    def close_handle(self, handle: int) -> None: ...
    def spawn(self, argv: Sequence[str], cwd: str | None) -> int: ...
    def kill_pid(self, pid: int) -> None: ...
    def pids_of(self, exe: str) -> set[int]: ...


class ThemeSetter(Protocol):
    def get(self) -> int | None: ...
    def set(self, value: int) -> None: ...


@dataclass(frozen=True)
class StressTarget:
    hwnd: int | None = None
    pid: int | None = None
    exe: str | None = None
    cwd: str | None = None


class StressRefused(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


class WinStressOps:
    def __init__(
        self,
        api: StressApi,
        config: WindowsStressConfig,
        guard: WindowsRegistryGuard | None,
        clock: Clock,
        theme_setter: ThemeSetter | None = None,
    ) -> None:
        self.api, self.config, self.guard, self.clock = api, config, guard, clock
        self.theme_setter = theme_setter
        self._dpi_index = 0
        self._job: int | None = None
        self._job_pid: int | None = None
        self._theme_original: int | None = None
        self._theme_changed = False

    def run(
        self, command: str, params: dict[str, Any], payload: str | None, ctx: StressTarget
    ) -> dict[str, Any]:
        if command == "resize":
            if ctx.hwnd is None:
                raise StressRefused("NO_WINDOW", "Hedef pencere yok")
            before = self.api.window_rect(ctx.hwnd)
            if before is None:
                raise StressRefused("NO_WINDOW", "Pencere dikdörtgeni alınamadı")
            size = params.get("size", "restore")
            if size in ("min", "max", "restore"):
                self.api.show_window(ctx.hwnd, size)
            else:
                if size == "tiny":
                    self.api.show_window(ctx.hwnd, "restore")
                    w, h = 120, 80
                elif size == "huge":
                    _, _, aw, ah = self.api.work_area(ctx.hwnd)
                    w, h = aw * 2, ah * 2
                elif isinstance(size, (list, tuple)) and len(size) == 2:
                    w, h = (max(1, min(10000, int(v))) for v in size)
                else:
                    raise StressRefused("UNSUPPORTED", "Pencere boyutu desteklenmiyor")
                self.api.set_window_rect(ctx.hwnd, before[0], before[1], w, h)
            return {"size": size, "before": list(before), "after": self.api.window_rect(ctx.hwnd)}
        if command == "dpi_change":
            if ctx.hwnd is None:
                raise StressRefused("NO_WINDOW", "Hedef pencere yok")
            old = self.api.window_dpi(ctx.hwnd) or 96
            values = self.config.dpi_values
            if not values:
                raise StressRefused("UNSUPPORTED", "DPI listesi boş")
            dpi = int(params["dpi"]) if "dpi" in params else values[self._dpi_index % len(values)]
            if "dpi" not in params:
                self._dpi_index += 1
            rect = self.api.window_rect(ctx.hwnd)
            if rect is None:
                raise StressRefused("NO_WINDOW", "Pencere dikdörtgeni alınamadı")
            new_rect = (
                rect[0],
                rect[1],
                max(1, round(rect[2] * dpi / old)),
                max(1, round(rect[3] * dpi / old)),
            )
            if not self.api.post_dpi_changed(ctx.hwnd, dpi, new_rect):
                raise StressRefused("NO_WINDOW", "DPI bildirimi başarısız")
            return {"from": old, "to": dpi, "rect": list(new_rect)}
        if command == "theme_toggle":
            if self.guard is None or self.theme_setter is None:
                raise StressRefused("NO_GUARD", "Tema koruması yok")
            current = self.theme_setter.get()
            if current is None:
                raise StressRefused("NO_GUARD", "Tema değeri okunamadı")
            if self._theme_original is None:
                self._theme_original = current
            value = 0 if current else 1
            self.theme_setter.set(value)
            self._theme_changed = True
            self.api.broadcast_setting_change("ImmersiveColorSet", 2000)
            self._theme_changed = value != self._theme_original
            return {"apps_light": value, "restored": not self._theme_changed}
        if command == "second_instance":
            if not ctx.exe:
                raise StressRefused("NO_PROCESS", "Hedef çalıştırılabilir dosyası yok")
            prior = self.api.pids_of(ctx.exe)
            spawned = self.api.spawn([ctx.exe], ctx.cwd)
            wait_ms = max(0, int(params.get("wait_ms", self.config.second_instance_wait_ms)))
            elapsed = 0
            while elapsed < wait_ms:
                step = min(100, wait_ms - elapsed)
                self.clock.sleep(step / 1000)
                elapsed += step
            new = self.api.pids_of(ctx.exe) - prior
            for pid in new:
                self.api.kill_pid(pid)
            return {
                "spawned_pid": spawned,
                "new_pids": sorted(new),
                "original_alive": ctx.pid in self.api.pids_of(ctx.exe) if ctx.pid else False,
                "second_stayed": bool(new),
            }
        if command == "paste":
            if ctx.hwnd is None:
                raise StressRefused("NO_WINDOW", "Hedef pencere yok")
            formats = self.api.clipboard_formats()
            text = self.api.clipboard_text()
            if any(fmt not in TEXT_CLIPBOARD_FORMATS for fmt in formats):
                raise StressRefused("CLIPBOARD_BUSY", "Metin dışı pano biçimi korunamıyor")
            content = (payload if payload is not None else "A" * self.config.paste_max_chars)[
                : self.config.paste_max_chars
            ]
            if not self.api.set_clipboard_text(content):
                raise StressRefused("CLIPBOARD_BUSY", "Pano kullanılamıyor")
            restored = False
            try:
                if not self.api.send_ctrl_v(ctx.hwnd):
                    raise StressRefused("NO_WINDOW", "Yapıştırma gönderilemedi")
                self.clock.sleep(0.2)
            finally:
                restored = self.api.restore_clipboard(text, formats)
            return {"chars": len(content), "restored": restored}
        if command == "trim_memory":
            if ctx.pid is None:
                raise StressRefused("NO_PROCESS", "Hedef süreç yok")
            usage = self.api.process_memory_bytes(ctx.pid)
            if usage is None:
                raise StressRefused("JOB_FAILED", "Bellek kullanımı okunamadı")
            level = params.get("level")
            heads = self.config.memory_headroom_mb
            if not heads:
                raise StressRefused("JOB_FAILED", "Bellek payı yapılandırılmamış")
            if self._job is not None and self._job_pid != ctx.pid:
                # Süreç yeniden başlatıldı: eski iş nesnesi artık boş, yenisi kurulur.
                self.api.close_handle(self._job)
                self._job, self._job_pid = None, None
            if self._job is None:
                job = self.api.create_job()
                if not self.api.assign_job(job, ctx.pid):
                    self.api.close_handle(job)
                    raise StressRefused("JOB_FAILED", "Süreç iş nesnesine atanamadı")
                self._job, self._job_pid = job, ctx.pid
            head = heads.get(str(level), min(heads.values()))
            limit = usage + head * 1024 * 1024
            if not self.api.set_job_memory_limit(self._job, limit):
                raise StressRefused("JOB_FAILED", "Bellek sınırı ayarlanamadı")
            hold = self.config.memory_limit_hold_ms
            self.clock.sleep(hold / 1000)
            if not self.api.set_job_memory_limit(self._job, None):
                raise StressRefused("JOB_FAILED", "Bellek sınırı kaldırılamadı")
            return {"level": level, "limit_mb": limit / 1048576, "usage_mb": usage / 1048576, "held_ms": hold}
        raise StressRefused("UNSUPPORTED", f"Desteklenmeyen stres komutu: {command}")

    def close(self) -> None:
        if self._theme_changed and self.theme_setter is not None and self._theme_original is not None:
            self.theme_setter.set(self._theme_original)
            self.api.broadcast_setting_change("ImmersiveColorSet", 2000)
            self._theme_changed = False
        if self._job is not None:
            self.api.set_job_memory_limit(self._job, None)
            self.api.close_handle(self._job)
            self._job = None
