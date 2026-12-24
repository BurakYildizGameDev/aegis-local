"""Kapatılmış ekranları kimin tuttuğunu koşu sırasında sorar — ADR 0061.

Yığında olmayan Activity iki ölçüm üst üste görülünce bellek dökümü alınır. Döküm uygulamanın bütün
belleğidir, kullanıcı verisi de içerebilir: bu bilgisayarın diskine yazılmaz, cihazdaki kopyası hemen silinir.
Dışarı yalnız sınıf ve alan adları çıkar.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import Any

from aegis.core.errors import DriverError
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.heap import HeapError, held_activities

REMOTE = "/data/local/tmp/aegis_heap.hprof"
MIN_EXCESS = 2  # PERF-MEM-002'nin eşiği
MAX_DUMPS = 4  # koşu başına; her biri uygulamayı birkaç saniye durdurur
MAX_BYTES = 256 * 1024 * 1024
WAIT_S, STEP_S = 30.0, 0.5
SHOWN = 5


class HolderProbe:
    def __init__(self, adb: AdbClient, package: str, sleep: Callable[[float], None]) -> None:
        self.adb = adb
        self.package = package
        self._sleep = sleep
        self._pid: int | None = None
        self._before = 0  # önceki ölçümdeki fazlalık
        self._asked_at = 0  # son dökümdeki fazlalık
        self._app_holds = False
        self._dumps = 0

    def sample(self, pid: int, excess: int) -> dict[str, Any] | None:
        """Ölçümden sonra çağrılır; döküm alındıysa olay kaydına yazılacak bildirimi döndürür."""
        if pid != self._pid:
            self._pid, self._before, self._asked_at, self._app_holds = pid, 0, 0, False
        lasting = min(excess, self._before)
        self._before = excess
        if self._app_holds or self._dumps >= MAX_DUMPS or lasting < self._asked_at + MIN_EXCESS:
            return None
        self._dumps += 1
        self._asked_at = excess
        notice: dict[str, Any] = {"name": "activity_holders", "pid": pid, "excess": excess}
        try:
            held = held_activities(self._dump(pid))
        except (DriverError, HeapError) as exc:
            return {**notice, "error": str(exc)[:200]}
        groups = Counter((self._short(h.activity), h.by_app, h.path) for h in held)
        self._app_holds = any(by_app for _, by_app, _ in groups)
        return {
            **notice,
            "held_by_app": sum(n for (_, by_app, _), n in groups.items() if by_app),
            "held_by_system": sum(n for (_, by_app, _), n in groups.items() if not by_app),
            "holders": [
                {"activity": activity, "by_app": by_app, "count": n, "path": list(path)}
                for (activity, by_app, path), n in groups.most_common(SHOWN)
            ],
        }

    def _short(self, name: str) -> str:
        return name.removeprefix(self.package) if name.startswith(f"{self.package}.") else name

    def _dump(self, pid: int) -> bytes:
        self.adb.shell("rm", "-f", REMOTE, check=False)
        try:
            # -g: dökümden önce iki temizlik ve sonlandırma; toplanmayı bekleyen ekranlar dökümde kalmaz
            out = self.adb.shell("am", "dumpheap", "-g", str(pid), REMOTE, check=False, timeout_s=WAIT_S)
            if out.rc != 0 or "Error" in out.output or "Exception" in out.output:
                raise HeapError(f"döküm alınamadı: {out.output.strip()[-150:]}")
            self._settle()
            return self.adb.exec_out("cat", REMOTE, timeout_s=60)
        finally:
            self.adb.shell("rm", "-f", REMOTE, check=False)

    def _settle(self) -> None:
        """`am dumpheap` bazı sürümlerde yazma bitmeden döner: boyut değişmeyene kadar beklenir."""
        last = -1
        for _ in range(int(WAIT_S / STEP_S)):
            shown = self.adb.shell("stat", "-c", "%s", REMOTE, check=False).stdout.strip()
            size = int(shown) if shown.isdigit() else 0
            if size > MAX_BYTES:
                raise HeapError(f"döküm çok büyük: {size // 1024**2} MB")
            if size and size == last:
                return
            last = size
            self._sleep(STEP_S)
        raise HeapError("döküm tamamlanmadı")
