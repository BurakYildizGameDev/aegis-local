"""Sızıntı şüphesini doğrulama — ADR 0039 eki.

Bellekte tutulan tek Activity kanıt değildir: sistem son kapatılanı bir süre tutabilir. Bu yüzden
PERF-MEM-002 en az ikilik artış ister. Sızıntılı ekran her süreçte bir kez açılıp kapanırsa artış birde
kalır ve hata kaçar (ölçüldü: T05, iki kabul koşusu). Keşif sırasında sayı artınca şüpheli ekran hemen
`REOPENS` kez daha açılıp kapatılır: gerçek sızıntı birikir, geçici tutma birikmez. Bulguyu yine oracle verir.

Oracle iki ölçüm ister; doğrulama bitince ikisi hemen alınır. Ölçüldü (T05, tohum 82): sayı 1'den 3'e çıktı,
ikinci ölçümden önce başka bir hata süreci öldürdü. Ölçümde artmayan pencere temize çıkar ve yeniden denenmez;
sonucu ölçülemeyen pencere sonraki süreçte yine şüpheli olabilir.

Sayı kendiliğinden eşiğe çıktıysa da ölçümler başka aksiyondan önce alınır (ADR 0084). Ölçüldü: T05'in kaçtığı
yedi koşunun dördünde sayı 2'ye çıkmış, sonraki dokunuşlardan biri süreci öldürmüştü.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from aegis.core.models import Action, ActionType, ScreenState, TelemetrySnapshot
from aegis.engine.navigation import find_path
from aegis.engine.screen_graph import action_signature
from aegis.engine.strategies.base import ScreenGraphView, leaves_app

REOPENS = 2
MAX_PROBES = 3  # koşu başına
MAX_STEPS = 12  # doğrulama başına aksiyon
PROOF_SAMPLES = 2  # doğrulama bitince art arda alınan ölçüm
ENOUGH = 2  # bu artışı oracle zaten sızıntı sayar
MAX_PROOFS = 2  # kendiliğinden eşiğe çıkan sayı için koşu başına ölçüm turu
PROOF_SPAN_S = 10.0  # ilk ölçümden sonuncuya: birkaç saniyelik zamanlayıcı bu sürede ekranı bırakır
MAX_SCREENS = 5  # pencere başına hatırlanan ekran


class LeakProbe:
    def __init__(self) -> None:
        self.suspect: str | None = None  # pencere adı
        self.probed: list[str] = []
        self._screens: dict[str, list[str]] = {}  # pencere → ekran kimlikleri, en yenisi başta
        self._window = ""
        self._visited: set[str] = set()  # son ölçümden beri görülen pencereler
        self._seen: Counter[str] = Counter()  # pencerenin görüldüğü ölçüm sayısı
        self._pid: int | None = None
        self._retained = 0
        self._floor: int | None = None
        self._inside = False
        self._closed = 0
        self._steps = 0
        self._before = 0  # şüphe doğduğunda tutulan Activity
        self._cleared: set[str] = set()  # yeniden açılınca sayısı artmayan pencereler
        self._proof: str | None = None  # doğrulaması bitti, ölçümü bekleniyor
        self._samples_due = 0
        self._proofs = 0
        self._proof_from = 0.0  # kanıt ölçümlerinin ilki

    @property
    def wants_sample(self) -> bool:
        return self._samples_due > 0

    def wait_s(self, now: float) -> float:
        """Son ölçümden önce beklenecek süre. Bellek dökümü çoğu zaman bu sürenin büyük bölümünü doldurur."""
        high = self._floor is not None and self._retained - self._floor >= ENOUGH
        if not high or self._samples_due != 1:
            return 0.0
        return max(0.0, PROOF_SPAN_S - (now - self._proof_from))

    def observe(self, screen: ScreenState) -> None:
        if not screen.is_target_app or not screen.window_name:
            return
        window = screen.window_name
        self._window = window
        self._visited.add(window)
        known = self._screens.setdefault(window, [])
        if screen.screen_hash in known:
            known.remove(screen.screen_hash)
        known.insert(0, screen.screen_hash)
        del known[MAX_SCREENS:]
        if self.suspect is None:
            return
        if window == self.suspect:
            self._inside = True
        elif self._inside:
            self._inside = False
            self._closed += 1
            if self._closed >= REOPENS:
                self._proof, self._samples_due = self.suspect, PROOF_SAMPLES
                self.suspect = None
                self._closed = self._steps = 0

    def on_telemetry(self, snapshot: TelemetrySnapshot, may_probe: bool = True) -> dict[str, Any] | None:
        """Yeni şüphe doğduysa olaya yazılacak bilgi. Şüphe yalnız keşifte (`may_probe`) doğar."""
        metrics = snapshot.metrics
        activities = metrics.get("activities")
        if activities is None or not metrics.get("gc_forced") or not snapshot.process_alive:
            return None
        retained = max(0, int(activities) - int(metrics.get("activity_records") or 0))
        if snapshot.pid != self._pid:
            self._pid, self._retained = snapshot.pid, 0
            self.abort()
        if self._samples_due:
            if self._samples_due == PROOF_SAMPLES:
                self._proof_from = snapshot.timestamp
            self._samples_due -= 1
            if not self._samples_due and self._proof is not None:
                if retained <= self._before:
                    self._cleared.add(self._proof)
                self._proof = None
            if not self._samples_due and self._floor is not None and retained - self._floor >= ENOUGH:
                self._proofs = MAX_PROOFS  # kanıt tamam, yeniden beklemeye gerek yok
        self._floor = retained if self._floor is None else min(self._floor, retained)
        windows = self._visited | ({self._window} if self._window else set())
        self._seen.update(windows)
        grew = retained > self._retained
        self._retained, self._visited = retained, set()
        if not may_probe or not grew or self.suspect is not None:
            return None
        if retained - self._floor >= ENOUGH:
            if not self._samples_due and self._proofs < MAX_PROOFS:
                self._proofs += 1
                self._samples_due = PROOF_SAMPLES
            return None
        if len(self.probed) >= MAX_PROBES or len(windows) < 2:
            return None
        # Ana ekran neredeyse her ölçümde görülür; şüpheli, artıştan önce görülenlerin en seyrek olanıdır.
        fresh = sorted((w for w in windows if w not in self._cleared), key=lambda w: (self._seen[w], w))
        if not fresh:
            return None
        self.suspect, self._before = fresh[0], retained
        self.probed.append(self.suspect)
        return {"window": self.suspect, "retained": retained}

    def next_action(self, screen: ScreenState, graph: ScreenGraphView) -> Action | None:
        if self.suspect is None or not screen.is_target_app:
            return None
        self._steps += 1
        if self._steps > MAX_STEPS:
            self.abort()
            return None
        if screen.window_name == self.suspect:
            back = Action(action_id="", type=ActionType.BACK, origin="explorer")
            if not leaves_app(graph, screen.screen_hash, action_signature(back)):
                return back
        else:
            paths = [
                p for goal in self._screens.get(self.suspect, ()) if (p := find_path(graph, screen, goal))
            ]
            if paths:
                step = min(paths, key=len)[0]
                return step.model_copy(update={"action_id": "", "origin": "explorer"})
        self.abort()
        return None

    def abort(self) -> None:
        """Doğrulama bitti ya da sürdürülemiyor (süreç öldü, yol yok)."""
        self.suspect = self._proof = None
        self._inside = False
        self._closed = self._steps = self._samples_due = 0
