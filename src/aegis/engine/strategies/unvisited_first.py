"""`unvisited_first` (varsayılan) — TDD-1 §7.3.

Sıra:
1. Bu ekranda hiç denenmemiş aksiyon varsa onlardan biri (tohumlu rastgele).
2. Yoksa: denenmemiş aksiyonu kalmış ve bilinen yoldan ulaşılabilen ekrana git (en yakın; eşitse en
   az ziyaret edilen). Yol `ScreenGraph.path_to` ile (BFS) bulunur ve adım adım oynatılır; ekran
   beklenenden farklı çıkarsa plan bırakılır; aynı hedefe giden plan `MAX_GOAL_FAILURES` kez saparsa o
   hedef bir daha seçilmez (gezinme döngüsü koruması).
3. Yoksa: bu ekranda doymamış (her aday < `SATURATION` kez denenmiş) ise en az denenen aksiyon.
   Çökme/ANR ile ilişkilenmiş aksiyonlar cezalıdır: aynı hatayı tekrar tekrar tetikleyip bütçe
   harcanmaz (A5'te T02: 16 aksiyonda 13 ANR).
4. Hepsi doymuşsa: ulaşılabilen, ziyaret sayısı en az ekrana git; o da yoksa en az denenen.

Tehlikeli öğeler (`dangerous_patterns`) yalnızca `dangerous_probability` ile seçilir. Ağaçsız
ekranda `coordinate_grid`'e devredilir.

(W9b) `explore.navigation_first` açıkken 1. ve 2. adım önce form dışı adaylarla yapılır (diyalog açanlar en
önde; `candidates.py` katmanları): bu ekranda denenmemiş gezinme adayı yoksa formdaki alanlara geçmeden önce
gezinme adayı kalmış ekrana gidilir. Sonra form adayları, sonra form adayı kalmış ekranlar gelir. W9
gerçek uygulama turunda keşif bütçesinin yarısından fazlası kırk denetimli tek bir sekmeli diyalogda
harcanıyor, menülerin açtığı pencerelere hiç gidilmiyordu.

(W9b) Pencere payı (`explore.max_actions_per_window`): aynı adlı pencerede art arda bu kadar karar verildiyse
ve başka bir pencerede denenmemiş aday kalmışsa oraya en kısa yoldan gidilir; yol bilinmiyorsa BACK (diyaloğu
kapatır) denenir. Ekran sınırı (`max_actions_per_screen`) burada işe yaramaz: açılır menüler ve sekmeler aynı
diyaloğu sürekli yeni ekran kimliklerine böler (W9b turunda bir ayarlar diyaloğu 170 aksiyon tuttu).
Ana pencereden uzak kalma da sınırlıdır: ana pencere (ilk geri dönülen pencere; aşağıda)
dışında art arda `2 × max_actions_per_window` karardan sonra, ana pencerede denenmemiş aday varsa oraya
dönülür. Birbirini açan diyaloglar (ayar → her görev için ayrı başlıklı alt diyalog) pencere adını sürekli
değiştirdiği için pencere başına sayaç dolmuyordu; ikinci W9b turunda keşif ana pencereye bir daha dönmedi.
Ana pencere ziyaret sayısıyla seçilmez: takılınan diyalog bir süre sonra en çok ziyaret edilen olur ve sınır
kendini kapatır (son W9b turunda iki pencere arasında 80 aksiyon).
(W10) Ana pencere, başka bir pencereden geri dönülen ilk pencerenin kendisidir; onu açan üst pencerelerden
birine sonradan dönülürse ana pencere o olur. Önceki kural (iki farklı pencereden girilen ilk pencere) kayıtlı
Notepad++ koşularının hepsinde "Bul" diyaloğunu seçiyordu: sekmeleri ayrı pencere adı taşır, birbirine geçer.

(W9b) Verimsiz gezinme: ana pencere dışında art arda `STALE_LIMIT` karar yeni bir aday denemediyse (hedefe
varmayan ya da varınca yeni bir şey bulamayan planlar) ve ana pencerede denenmemiş aday varsa, oraya varana
kadar BACK yapılır. Plan başarısızlığı hedef başına sayılır; çok hedefli bir diyalogda döngüyü tek başına
kesmez.
"""

from __future__ import annotations

import random
from typing import ClassVar

from aegis.core.config import ExploreSection
from aegis.core.models import Action, ActionResult, ActionType, Capability, DeviceInfo, ScreenState
from aegis.engine.strategies.base import BudgetView, ExplorationStrategy, ScreenGraphView, leaves_app
from aegis.engine.strategies.candidates import FORM, ActionPolicy, Candidate, build_candidates
from aegis.engine.strategies.coordinate_grid import CoordinateGrid

SATURATION = 2
FAULTY_PENALTY = 3
MAX_GOAL_FAILURES = 3
BACK_SIG = "back"
STALE_LIMIT = 12


class UnvisitedFirst(ExplorationStrategy):
    name: ClassVar[str] = "unvisited_first"

    def __init__(self, capabilities: frozenset[Capability], explore: ExploreSection | None = None) -> None:
        self.capabilities = capabilities
        self.policy = ActionPolicy.from_config(explore)
        self.dangerous_p = explore.dangerous_probability if explore else 0.05
        self.navigation_first = explore.navigation_first if explore else True
        self.window_share = explore.max_actions_per_window if explore else 40
        self.window_of: dict[str, str] = {}  # ekran → pencere adı (yalnız hedef uygulama)
        self._window: str | None = None
        self._window_streak = 0
        self._away_streak = 0  # ana pencere dışında art arda verilen karar
        self._home: str | None = None
        self._opener: dict[str, str] = {}  # pencere → ilk girildiği pencere ("": bilinmiyor)
        self._last_target_window = ""
        self._stale = 0  # yeni aday denemeden art arda verilen karar
        self._retreat_from: str | None = None  # verimsizlik BACK'inin yapıldığı pencere
        self.grid = CoordinateGrid(capabilities, explore)
        self.frontier: dict[
            str, int
        ] = {}  # ekran → son görüldüğünde denenmemiş (güvenli) gezinme adayı sayısı
        self.form_frontier: dict[str, int] = {}  # ekran → denenmemiş form adayı (navigation_first açıkken)
        self._plan: list[Action] = []
        self._goal: str | None = None
        self.goal_failures: dict[str, int] = {}

    def on_device(self, device: DeviceInfo) -> None:
        self.grid.on_device(device)

    def reset_plan(self) -> None:
        self._drop_plan()
        # Kurtarma ya da yeniden başlatma: sonraki pencereye keşif dönmüş sayılmaz (karşılama penceresi).
        self._last_target_window = ""

    def _drop_plan(self) -> None:
        self._plan = []
        self._goal = None

    def on_result(self, action: Action, result: ActionResult, new_screen: ScreenState) -> None:
        self._check_plan(new_screen.screen_hash)

    def _check_plan(self, here: str) -> None:
        """Plan beklenen ekrandan devam etmiyorsa bırakılır ve hedefin başarısızlığı sayılır."""
        if self._goal is None:
            return
        expected = self._plan[0].screen_hash_before if self._plan else self._goal
        if here == expected:
            if not self._plan:
                self.goal_failures.pop(self._goal, None)  # hedefe varıldı
                self._goal = None
            return
        self.goal_failures[self._goal] = self.goal_failures.get(self._goal, 0) + 1
        self._plan = []
        self._goal = None

    # ------------------------------------------------------------ seçim
    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action | None:
        if not screen.tree_available:
            self._drop_plan()
            return self.grid.next_action(screen, graph, rng, budget)
        h = screen.screen_hash
        self._check_plan(h)
        window = screen.window_name if screen.is_target_app else ""
        if window:
            self.window_of[h] = window
            self._note_window(window)
        if window != self._window:
            self._window, self._window_streak = window, 0
        self._window_streak += 1
        home = self._home_window(graph)
        self._away_streak = 0 if not window or window == home else self._away_streak + 1
        if (retreat := self._retreat(h, window, home, graph)) is not None:
            return retreat
        self._stale += 1  # yeni bir aday seçilirse aşağıda sıfırlanır
        if self._plan:
            return self._fresh(self._plan.pop(0))

        candidates = build_candidates(screen, self.capabilities, self.policy, rng, include_rotate=True)
        safe = [c for c in candidates if not c.dangerous]
        if len(safe) > 1 and leaves_app(graph, h, BACK_SIG):
            safe = [c for c in safe if c.signature != BACK_SIG]  # (W9b) BACK burada uygulamayı kapatıyor
        risky = [c for c in candidates if c.dangerous]
        untried = [c for c in safe if c.signature != BACK_SIG and graph.tried_count(h, c.signature) == 0]
        if self.navigation_first:
            form_untried = [c for c in untried if c.tier >= FORM]
            untried = [c for c in untried if c.tier < FORM]
        else:
            form_untried = []
        self.frontier[h] = len(untried)
        self.form_frontier[h] = len(form_untried)

        if self.window_share and window and self._away_streak > 2 * self.window_share and home:
            step = self._leave_window(h, window, graph, only=home)
            if step is not None:
                return step
        if self.window_share and window and self._window_streak > self.window_share:
            step = self._leave_window(h, window, graph)
            if step is not None:
                return step

        if risky and rng.random() < self.dangerous_p:
            fresh = [c for c in risky if graph.tried_count(h, c.signature) == 0] or risky
            return rng.choice(fresh).action
        if untried:
            if self.navigation_first:
                top = min(c.tier for c in untried)
                untried = [c for c in untried if c.tier == top]
            self._stale = 0
            return rng.choice(untried).action

        goal = self._goal_with_frontier(h, graph, self.frontier)
        if goal is not None and (step := self._start_plan(goal, h, graph)) is not None:
            return step

        if form_untried:
            self._stale = 0
            return rng.choice(form_untried).action
        goal = self._goal_with_frontier(h, graph, self.form_frontier)
        if goal is not None and (step := self._start_plan(goal, h, graph)) is not None:
            return step

        if safe and not self._saturated(h, safe, graph):
            return self._least_tried(h, safe, graph, rng)

        goal = self._least_visited(h, graph)
        if goal is not None and (step := self._start_plan(goal, h, graph)) is not None:
            return step
        return self._least_tried(h, safe, graph, rng) if safe else None

    # ------------------------------------------------------------ yardımcılar
    @staticmethod
    def _fresh(template: Action) -> Action:
        return template.model_copy(update={"action_id": "", "origin": "explorer"})

    def _start_plan(self, goal: str, here: str, graph: ScreenGraphView) -> Action | None:
        path = graph.path_to(goal, here)
        if not path:
            return None
        self._plan = list(path[1:])
        self._goal = goal
        return self._fresh(path[0])

    def _goal_with_frontier(self, here: str, graph: ScreenGraphView, frontier: dict[str, int]) -> str | None:
        if not frontier:
            return None
        reachable = graph.reachable(here)
        options = [
            (dist, graph.visit_count(h), h)
            for h, dist in reachable.items()
            if h != here and frontier.get(h, 0) > 0 and self._usable(h)
        ]
        return min(options)[2] if options else None

    def _home_window(self, graph: ScreenGraphView) -> str:
        """`_note_window`'un seçtiği ana pencere; henüz yoksa en çok ziyaret edilen."""
        if self._home is not None:
            return self._home
        visits: dict[str, int] = {}
        for screen_hash, name in self.window_of.items():
            visits[name] = visits.get(name, 0) + graph.visit_count(screen_hash)
        return max(visits, key=lambda name: visits[name]) if visits else ""

    def _note_window(self, window: str) -> None:
        previous, self._last_target_window = self._last_target_window, window
        if previous == window:
            return
        if window not in self._opener:
            self._opener[window] = previous
        elif previous and (self._home is None or self._opened(window, self._home)):
            self._home = window

    def _opened(self, ancestor: str, window: str) -> bool:
        """`window`, `ancestor`'dan (doğrudan ya da ara pencerelerle) mı açılmıştı?"""
        seen: set[str] = set()
        while (window := self._opener.get(window, "")) and window not in seen:
            if window == ancestor:
                return True
            seen.add(window)
        return False

    def _retreat(self, here: str, window: str, home: str, graph: ScreenGraphView) -> Action | None:
        """Verimsiz gezinmede ana pencereye varana kadar BACK; pencereyi değiştirmeyen BACK yinelenmez."""
        origin, self._retreat_from = self._retreat_from, None
        if (
            not self.window_share
            or self._stale < STALE_LIMIT
            or not window
            or window == home
            or Capability.BACK not in self.capabilities
            or leaves_app(graph, here, BACK_SIG)
            or not any(
                w == home and (self.frontier.get(s, 0) > 0 or self.form_frontier.get(s, 0) > 0)
                for s, w in self.window_of.items()
            )
        ):
            return None
        if origin == window:
            self._stale = STALE_LIMIT // 2
            return None
        self._drop_plan()
        self._retreat_from = window
        return Action(action_id="", type=ActionType.BACK, origin="explorer")

    def _leave_window(
        self, here: str, window: str, graph: ScreenGraphView, only: str | None = None
    ) -> Action | None:
        """Pencere payı doldu: başka pencerede (`only` verildiyse yalnız o pencerede) denenmemiş adayı olan
        ekrana git, yol yoksa BACK."""
        elsewhere = {
            s
            for s, w in self.window_of.items()
            if w != window
            and (only is None or w == only)
            and (self.frontier.get(s, 0) > 0 or self.form_frontier.get(s, 0) > 0)
            and self._usable(s)
        }
        if not elsewhere:
            return None
        reachable = graph.reachable(here)
        options = sorted((dist, graph.visit_count(s), s) for s, dist in reachable.items() if s in elsewhere)
        for _, _, goal in options:
            if (step := self._start_plan(goal, here, graph)) is not None:
                return step
        if Capability.BACK not in self.capabilities:
            return None
        # BACK pencereyi kapatmadıysa bir süre sonra yeniden; ana pencereye dönüşte birkaç karar sonra.
        self._window_streak = self.window_share // 2
        if only is not None:
            self._away_streak = 2 * self.window_share - 2
        return Action(action_id="", type=ActionType.BACK, origin="explorer")

    def _least_visited(self, here: str, graph: ScreenGraphView) -> str | None:
        reachable = graph.reachable(here)
        options = [
            (graph.visit_count(h), dist, h) for h, dist in reachable.items() if h != here and self._usable(h)
        ]
        if not options:
            return None
        best = min(options)
        return best[2] if best[0] < graph.visit_count(here) else None

    def _usable(self, goal: str) -> bool:
        return self.goal_failures.get(goal, 0) < MAX_GOAL_FAILURES

    @staticmethod
    def _score(here: str, c: Candidate, graph: ScreenGraphView) -> int:
        return graph.tried_count(here, c.signature) + FAULTY_PENALTY * graph.faulty_count(here, c.signature)

    def _saturated(self, here: str, safe: list[Candidate], graph: ScreenGraphView) -> bool:
        return all(self._score(here, c, graph) >= SATURATION for c in safe if c.signature != BACK_SIG)

    def _least_tried(
        self, here: str, safe: list[Candidate], graph: ScreenGraphView, rng: random.Random
    ) -> Action:
        best = min(self._score(here, c, graph) for c in safe)
        return rng.choice([c for c in safe if self._score(here, c, graph) == best]).action
