"""Kapatılmış ekranları kimin tuttuğunu koşu sırasında sorar — ADR 0061.

Yığında olmayan Activity iki ölçüm üst üste görülünce bellek dökümü alınır. Uygulama tutuyor görünüyorsa bir
süre sonra yeniden bakılır: birkaç saniyelik zamanlayıcı da kapatılmış ekranı tutar, ama sızıntı değildir.
Araç süreci kendisi öldürecekse kanıt onunla gitmesin diye önce son bir kez bakılır.
Döküm uygulamanın bütün belleğidir, kullanıcı verisi de içerebilir: bu bilgisayarın diskine yazılmaz,
cihazdaki kopyası hemen silinir. Dışarı yalnız sınıf ve alan adları çıkar.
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
MAX_DUMPS = 6  # koşu başına; her biri uygulamayı birkaç saniye durdurur
MAX_BYTES = 256 * 1024 * 1024
WAIT_S, STEP_S = 30.0, 0.5
SHOWN = 5
RECHECK_S = 12.0  # ikinci bakışa kadar (ölçüldü: No Thanks'in 5 sn'lik açılış sayacı)


class HolderProbe:
    def __init__(
        self, adb: AdbClient, package: str, sleep: Callable[[float], None], now: Callable[[], float]
    ) -> None:
        self.adb = adb
        self.package = package
        self._sleep = sleep
        self._now = now
        self._pid: int | None = None
        self._before = 0  # önceki ölçümdeki fazlalık
        self._asked_at = 0  # son dökümdeki fazlalık
        self._confirmed = False
        self._recheck_at: float | None = None
        # tutan → (ilk görüldüğü an, ekran sayısı)
        self._first_seen: dict[tuple[str, tuple[str, ...]], tuple[float, int]] = {}
        self._dumps = 0

    def sample(self, pid: int, excess: int, foreground: bool = True) -> dict[str, Any] | None:
        """Ölçümden sonra çağrılır; döküm alındıysa olay kaydına yazılacak bildirimi döndürür. Arka planda
        yalnız sayı saklanır: Android oradaki süreci dondurabilir, döküm yanıtsız kalır."""
        if pid != self._pid:
            self._pid, self._before, self._asked_at = pid, 0, 0
            self._confirmed, self._recheck_at = False, None
            self._first_seen.clear()  # her açılışta yeniden kurulan sayaç kalıcı görünmesin
        lasting = min(excess, self._before)
        self._before = excess
        return self._look(pid, excess) if foreground and self._due(lasting) else None

    def before_kill(self, pids: tuple[int, ...]) -> dict[str, Any] | None:
        """Araç bu süreci öldürmek üzere. Kör turda üç uygulamanın sızıntısı tek ölçümden sonra böyle kanıtsız
        kalmıştı."""
        if self._pid not in pids or not self._due(self._before):
            return None
        return self._look(self._pid, self._before)

    def _due(self, excess: int) -> bool:
        if self._confirmed or self._dumps >= MAX_DUMPS:
            return False
        if self._recheck_at is not None:
            return self._now() >= self._recheck_at
        return excess >= self._asked_at + MIN_EXCESS

    def _look(self, pid: int, excess: int) -> dict[str, Any]:
        self._recheck_at = None
        self._dumps += 1
        self._asked_at = excess
        notice: dict[str, Any] = {"name": "activity_holders", "pid": pid, "excess": excess}
        try:
            held = held_activities(self._dump(pid))
        except (DriverError, HeapError) as exc:
            return {**notice, "error": str(exc)[:200]}
        groups = Counter((self._short(h.activity), h.by_app, h.path) for h in held)
        self._confirmed = self._lasting(groups)
        if not self._confirmed and any(by_app for _, by_app, _ in groups):
            self._recheck_at = self._now() + RECHECK_S
        return {
            **notice,
            "confirmed": self._confirmed,
            "held_by_app": sum(n for (_, by_app, _), n in groups.items() if by_app),
            "held_by_system": sum(n for (_, by_app, _), n in groups.items() if not by_app),
            "holders": [
                {"activity": activity, "by_app": by_app, "count": n, "path": list(path)}
                for (activity, by_app, path), n in groups.most_common(SHOWN)
            ],
        }

    def _lasting(self, groups: Counter[tuple[str, bool, tuple[str, ...]]]) -> bool:
        """Aynı tutan bu sürecin daha önceki bir dökümünde de vardı ve o günden beri bırakmadı mı?"""
        found = False
        now = self._now()
        for (activity, by_app, path), count in groups.items():
            if by_app:
                seen, before = self._first_seen.setdefault((activity, path), (now, count))
                found = found or (now - seen >= RECHECK_S and count >= before)
        return found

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
