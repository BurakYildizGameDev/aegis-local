"""Ağ kaosu fazı (NET_CHAOS) — TDD-1 §14.3, ADR 0033.

Proxy bu fazda yanıtları bozar; burası uygulamaya istek göndertir ve olanı bozuk yanıta bağlar:

- **İstek kaynakları:** uygulamanın yeniden açılması (açılışta istek gönderiyorsa) ve koşu boyunca istek
  tetiklediği görülen dokunuşlar. Bu fazda hiç denenmemiş uç nokta öne geçer (ADR 0089), sonra uç nokta
  başına en az denenmiş kaynak. Denenmemişi kalmayınca aralarda birer keşif aksiyonu yapılır.
  Kısa fazda rastgele gezinti çoğu uç noktaya hiç istek göndertmezdi.
- **Çökme:** olay zamanından önceki `window_s` içinde bozulan akışlar. Çökme bloğu ~1 sn geç geldiği için
  olayın kendi zamanı esas alınır. İstisna metninde bozulan alanın adı geçiyorsa o akış öne alınır.
- **Bitmeyen yüklenme:** bozuk yanıttan sonra yüklenme göstergesi `loading_timeout_s` boyunca kaybolmadı.
  Bu sürede ekrana dokunulmaz. Kaos dışında da göstergesi duran pencereler sayılmaz.
"""

from __future__ import annotations

import re
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any

from aegis.core.config import ChaosConfig
from aegis.core.models import Action, ActionType, ScreenState
from aegis.core.network import FlowSummary
from aegis.engine.navigation import find_path, is_visible
from aegis.engine.screen_graph import action_signature
from aegis.engine.strategies.base import ScreenGraphView

REOPEN = "reopen"
MAX_FLOWS = 50  # çökmeyle eşleştirmek için hatırlanan bozuk akış
MAX_CULPRITS = 3
MAX_STEPS = 6  # bir kaynağa gitmek için en fazla aksiyon
MAX_FAILURES = 2  # bu kadar kez ulaşılamayan kaynağa artık gidilmez; ekranına gelinirse kullanılır
MAX_IDLE_REOPENS = 3  # art arda bu kadar açılışta istek gitmediyse yeniden açmak bırakılır
MAX_LOOKUPS = 12  # denenmemiş uç noktası olan kaynaklardan bir turda yolu aranan
WAIT_MS = 1000
RESTART_S = 0.5  # yeniden başlatma isteğinden bu kadar sonraki çökme hâlâ eski sürecindir (ADR 0088)
PENDING_S = 7.0  # yanıtı gelmeyen istek bu kadar beklenir: en uzun kural gecikmesi 5 sn


@dataclass
class _Source:
    action: Action | None  # None: uygulamayı yeniden aç
    endpoints: set[str] = field(default_factory=set)
    used: int = 0
    failures: int = 0
    missed: int = 0  # ulaşılamayan denemeler; `failures`'ın tersine yeniden açılışta sıfırlanmaz


@dataclass(frozen=True)
class _Disrupted:
    at: float  # yanıtın uygulamaya ulaştığı an (motor saati)
    seq: int
    flow: FlowSummary


def _is_here(source: _Source, screen: ScreenState, graph: ScreenGraphView) -> bool:
    """Kaynağın düğmesi bu ekranda mı? Aynı pencerenin başka bir hâli de olur: liste dolunca ekran kimliği
    değişir, düğme yerinde durur."""
    if source.action is None:
        return False
    target = str(source.action.screen_hash_before)
    if screen.screen_hash == target:
        return True
    return target in graph.siblings(screen.screen_hash) and is_visible(screen, source.action.target)


class ChaosDriver:
    def __init__(self, config: ChaosConfig) -> None:
        self.config = config
        self._sources: dict[str, _Source] = {}
        self._flows: deque[_Disrupted] = deque(maxlen=MAX_FLOWS)
        self._goal: str | None = None
        self._last_goal: str | None = None
        self._steps = 0
        self._explore = False  # sıradaki aksiyon keşfin
        self._tried: set[str] = set()  # bu fazda kaosun istettiği uç noktalar
        self._launch_crashed = False  # bozuk açılış yanıtı uygulamayı çökertti
        self._idle_reopens = 0  # son istekli açılıştan beri kaosun yaptığı açılışlar
        self._returned = False  # bu hedef için uygulama başa döndürüldü
        self._last_spinner: str | None = None  # önceki gözlemde göstergesi olan pencere
        self._usual: set[str] = set()  # kaos yokken de göstergesi duran pencereler
        self._loading_since: float | None = None
        self._asked = False  # az önce istek tetikleyen dokunuş yapıldı
        self._pending_since: float | None = None  # o isteğin yanıtı ve göstergesi bekleniyor
        self._reported: set[str] = set()
        self.rules: Counter[str] = Counter()
        self.performed: Counter[str] = Counter()

    # ------------------------------------------------------------ istekler
    def on_flow(self, flow: FlowSummary, at: float, seq: int, trigger: Action | None, launched: bool) -> None:
        """Uygulamanın akışı. `launched`: tetikleyen aksiyon yok, istek uygulama açılırken gönderildi.

        Setup flow'un (giriş) başlattığı istekler de açılışındır: giriş ekranına yalnızca yeniden açınca
        dönülür, oturum hatırlanıyorsa aynı istekler açılışta gider."""
        if flow.chaos is not None:
            self.rules[flow.chaos.rule_id] += 1
            self._flows.append(_Disrupted(at, seq, flow))
        endpoint = f"{flow.method} {flow.host}{flow.path_template}"
        opening = trigger is not None and (
            trigger.origin == "setup_flow" or trigger.type in {ActionType.RESET, ActionType.LAUNCH}
        )
        if launched or opening:
            self._idle_reopens = 0
            self._sources.setdefault(REOPEN, _Source(None)).endpoints.add(endpoint)
            return
        if trigger is None or trigger.type is not ActionType.TAP or trigger.target is None:
            return
        here = trigger.screen_hash_before
        if here is None or here.startswith("img:") or trigger.params.get("dangerous"):
            return
        key = f"{here}|{action_signature(trigger)}"
        self._sources.setdefault(key, _Source(trigger)).endpoints.add(endpoint)

    # ------------------------------------------------------------ aksiyon seçimi
    def next_action(self, screen: ScreenState, graph: ScreenGraphView) -> Action | None:
        """Sıradaki aksiyon; None → keşif stratejisi."""
        fresh = self._fresh(screen, graph) if self._goal is None else None
        if self._explore:
            self._explore = False
            if fresh is None:
                return None
        if self._goal is None:
            # Ölçüldü (WT14, koşu 52209812011): üç kaynak da yolu olmayan bir formdayken elendi,
            # açılış hakkı bitince sayaç sıfırlanmadı. Ana ekrana dönüldü, "Yenile"ye basılmadı.
            live = [
                (k, s)
                for k, s in self._sources.items()
                if s.failures < MAX_FAILURES or _is_here(s, screen, graph)
            ]
            # Ölçüldü (WT14): giriş isteği açılış sayıldı ama oturum hatırlanınca açılışta istek gitmiyordu;
            # faz uygulamayı 14 kez boşuna açtı.
            if not self.config.reopen_app or self._idle_reopens >= MAX_IDLE_REOPENS:
                live = [(k, s) for k, s in live if k != REOPEN]
            if not live:
                return None
            # Açılış istekleri her kullanıcıda, her açılışta gider: sıranın yarısı onlarındır.
            others = [(k, s) for k, s in live if k != REOPEN]
            reopen = len(others) < len(live) and (not others or self._last_goal != REOPEN)
            if fresh is not None and self._launch_crashed:
                reopen = False  # aynı çökme her açılışta ~8 sn alır; önce öteki istekler
            # Ulaşılamayan deneme de sayılır: yoksa hiç kullanılmamış ama yolu olmayan kaynak her turda
            # yeniden seçiliyor, ötekilere sıra gelmiyordu (X13, tohum 91).
            least = (
                min(others, key=lambda i: (i[1].used + i[1].missed) / len(i[1].endpoints))[0]
                if others
                else ""
            )
            self._goal = self._last_goal = REOPEN if reopen else fresh or least
            self._steps = 0
            self._returned = False
        source = self._sources[self._goal]
        template = source.action
        if template is None:
            self._done(source)
            self._idle_reopens += 1
            return self._restart(REOPEN)
        target = str(template.screen_hash_before)
        if _is_here(source, screen, graph):
            self._done(source)
            self._asked = True
            return _fresh(template)
        path = find_path(graph, screen, target) if self._steps < MAX_STEPS else None
        if not path and source.used and not self._returned:
            # Daha önce ulaşılmıştı; keşif geri dönüşü bilinmeyen bir pencereye girdi. Baştan gidilir.
            self._returned = True
            self._steps = 0
            return self._restart("return")
        if not path:
            source.failures += 1
            source.missed += 1
            self._goal = None
            return None
        self._steps += 1
        return _fresh(path[0])

    def _fresh(self, screen: ScreenState, graph: ScreenGraphView) -> str | None:
        """Bu ekrandan ulaşılabilen, bu fazda hiç denenmemiş uç noktası olan kaynak.

        Ölçüldü (52619803756 ve 52619809166): 50 sn'lik fazda ana ekrandan tek dokunuş uzaktaki aramaya sıra
        gelmedi; süre yinelenen açılış çökmelerine ve başka ekranlara giden keşif adımlarına gitti."""
        found = [
            (source.missed, -len(source.endpoints - self._tried), key)
            for key, source in self._sources.items()
            if source.action is not None and source.endpoints - self._tried
        ]
        found.sort(key=lambda item: item[:2])
        for _, _, key in found[:MAX_LOOKUPS]:
            source = self._sources[key]
            if _is_here(source, screen, graph):
                return key
            assert source.action is not None
            path = find_path(graph, screen, str(source.action.screen_hash_before))
            if path and len(path) <= MAX_STEPS:
                return key
            source.missed += 1  # sonraki turda başka adaylara bakılır
        return None

    def launch_crashed(self) -> None:
        self._launch_crashed = True

    def _restart(self, reason: str) -> Action:
        for source in self._sources.values():
            source.failures = 0  # baş ekrandan yol olabilir
        return Action(
            action_id="",
            type=ActionType.RESET,
            params={"level": "restart", "chaos": reason},
            origin="chaos",
        )

    def _done(self, source: _Source) -> None:
        source.used += 1
        self._tried |= source.endpoints
        self.performed[REOPEN if source.action is None else "request"] += 1
        self._goal = None
        self._explore = True

    def abort(self) -> None:
        """Kurtarma başladı: yarım kalan gezinme bırakılır."""
        self._goal = None
        self._loading_since = self._pending_since = None
        self._asked = False

    # ------------------------------------------------------------ çökme
    def before(self, at: float, text: str = "", started: float = 0.0) -> list[dict[str, Any]]:
        """`at` anındaki çökmeden önceki `window_s` içinde bozulan akışlar; en olası neden başta.
        `started`: uygulamanın son başlatılışı. Ondan önceki yanıtlar eski süreçteydi; çökme de eski
        sürecinse (başlatmadan önce ya da hemen ardından) sınır uygulanmaz."""
        since = max(at - self.config.window_s, started if at - started > RESTART_S else 0.0)
        near = [f for f in self._flows if since <= f.at <= at]
        near.sort(key=lambda f: (not _names_field(f.flow, text), at - f.at))
        return [describe(f.seq, f.flow, at - f.at) for f in near[:MAX_CULPRITS]]

    # ------------------------------------------------------------ yüklenme
    def watch(
        self, screen: ScreenState, now: float, active: bool, left_s: float = float("inf")
    ) -> tuple[Action | None, dict[str, Any] | None]:
        """(beklenecekse WAIT aksiyonu, bitmeyen yüklenme bulunduysa olay verisi)."""
        window = screen.window_name or screen.screen_hash
        asked, self._asked = self._asked, False
        loading = screen.is_target_app and any(e.attributes.get("progress") for e in screen.elements)
        if not loading:
            self._last_spinner = self._loading_since = self._pending_since = None
            return None, None
        if not active:
            if self._last_spinner == window:
                self._usual.add(window)  # art arda iki gözlemde duruyor: bu ekranda hep var
            self._last_spinner = window
            return None, None
        if window in self._usual or window in self._reported:
            return None, None
        if self._loading_since is None:
            if not any(0 <= now - f.at <= self.config.window_s for f in self._flows):
                # Akış yanıt gelince yazılır: geciken yanıt beklenmezse keşif ekrandan ayrılıyordu.
                if asked:
                    self._pending_since = now
                if self._pending_since is None or now - self._pending_since >= PENDING_S:
                    return None, None
                return _wait(), None
            if left_s < self.config.loading_timeout_s:
                return None, None  # faz önce biter: sonuçsuz beklemek yerine öteki yanıtlar denenir
            self._loading_since = now
        waited = now - self._loading_since
        if waited < self.config.loading_timeout_s:
            return _wait(), None
        self._reported.add(window)
        since = self._loading_since
        self._loading_since = None
        causes = [f for f in self._flows if since - self.config.window_s <= f.at <= since]
        return None, {
            "window_name": screen.window_name,
            "screen_hash": screen.screen_hash,
            "waited_s": round(waited, 1),
            "chaos": [describe(f.seq, f.flow, since - f.at) for f in reversed(causes[-MAX_CULPRITS:])],
        }

    def summary(self) -> dict[str, Any] | None:
        if not self.rules and not self.performed:
            return None
        return {
            "disrupted": sum(self.rules.values()),
            "rules": dict(sorted(self.rules.items())),
            "reopened": self.performed[REOPEN],
            "requests_repeated": self.performed["request"],
        }


def _wait() -> Action:
    params = {"ms": WAIT_MS, "chaos": "loading"}
    return Action(action_id="", type=ActionType.WAIT, params=params, origin="chaos")


def describe(seq: int, flow: FlowSummary, after_s: float) -> dict[str, Any]:
    """Olaya yazılan kısa tanım; gövdeler `network_flow` olayında (`seq`)."""
    assert flow.chaos is not None
    return {
        "seq": seq,
        "flow_id": flow.flow_id,
        "method": flow.method,
        "host": flow.host,
        "path_template": flow.path_template,
        "rule_id": flow.chaos.rule_id,
        "effect": flow.chaos.effect,
        "field": flow.chaos.field,
        "detail": flow.chaos.detail,
        "after_s": round(after_s, 2),
    }


def _names_field(flow: FlowSummary, text: str) -> bool:
    name = (flow.chaos.field if flow.chaos is not None else None) or ""
    leaf = name.replace("[]", "").rsplit(".", 1)[-1]
    return bool(leaf) and re.search(rf"(?<!\w){re.escape(leaf)}(?!\w)", text) is not None


def _fresh(template: Action) -> Action:
    params = {k: v for k, v in template.params.items() if k not in {"stress", "replay_of"}}
    return template.model_copy(update={"action_id": "", "origin": "chaos", "params": params})
