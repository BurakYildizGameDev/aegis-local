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

(W10) Dal payı: ana pencereden açılan bir pencere ve onun açtıkları tek daldır; dalın toplam payı
`max_actions_per_window` karardır. Adsız pencere (menü, açılır liste) onu açan pencereye yazılır. Payı dolan
dala, başka yerde aday kaldıkça gidilmez, içindeyken de çıkılır. Notepad++'ın beş sekmeli "Bul" diyaloğu her
sekme için ayrı pay alıyor, keşfin üçte ikisini tüketiyordu. Pencereler başlığın uygulama adı kısmıyla ayırt
edilir (`window_key`): belge adı ya da "değişti" yıldızı değişince ana pencere yeni bir pencere sayılmaz.
Keşif gerçek ana pencereden ilk adımda çıkıp hiç dönmediyse bir alt pencere ana sanılır (ShareX, %14).
Bu yüzden payı dolan ana pencerenin açanında iş varsa ana pencere geçici olarak o sayılır ve oraya dönülür.
BACK uygulamayı kapatıyorsa ya da pencereyi kapatmıyorsa (açan bir karşılama penceresiydi) seçim geri alınır.

(W9b) Verimsiz gezinme: ana pencere dışında art arda `STALE_LIMIT` karar yeni bir aday denemediyse (hedefe
varmayan ya da varınca yeni bir şey bulamayan planlar) ve ana pencerede denenmemiş aday varsa, oraya varana
kadar BACK yapılır. Plan başarısızlığı hedef başına sayılır; çok hedefli bir diyalogda döngüyü tek başına
kesmez.
Gidilen ekranda denenmemiş aday varsa geri dönülmez, önce o denenir. Ana pencereye dönülünce sayaç baştan
başlar: oradaki adaya yol bilinmiyorsa kural her pencereyi açılır açılmaz kapatıyordu (2 saatlik Android
koşusunun 44 dakikası "ayarlar → geri" ile geçti).
"""

from __future__ import annotations

import random
import re
from typing import ClassVar

from aegis.core.config import ExploreSection
from aegis.core.models import Action, ActionResult, ActionType, Capability, DeviceInfo, ScreenState
from aegis.engine.strategies.base import (
    BudgetView,
    ExplorationStrategy,
    ScreenGraphView,
    keeps_leaving,
    leaves_app,
)
from aegis.engine.strategies.candidates import FORM, ActionPolicy, Candidate, build_candidates, with_sideways
from aegis.engine.strategies.coordinate_grid import CoordinateGrid
from aegis.engine.strategies.hardware_keys import HardwareKeys
from aegis.engine.strategies.novelty import Novelty

SATURATION = 2
FAULTY_PENALTY = 3
MAX_GOAL_FAILURES = 3
BACK_SIG = "back"
STALE_LIMIT = 12
BLANK_WAIT_MS = 5000
BLANK_WAIT_LIMIT = 3  # içeriksiz ekranda sonuçsuz kalan en çok bu kadar bekleme
CLIMB_BACKS = 3  # üst pencereye dönmek için ana pencere adayında en çok bu kadar BACK
BRANCH_HOLD = 4  # payı dolan dalda BACK pencereyi kapatmadıysa yeniden denemeden önceki karar sayısı
_RESTARTING = frozenset({ActionType.ROTATE, ActionType.BACK})
_TITLE_SEPARATOR = re.compile(r"\s[-–—]\s")


def window_key(name: str) -> str:
    """Pencerenin kararlı adı: "belge - Uygulama" başlığında son parça, "değişti" işareti olmadan."""
    return _TITLE_SEPARATOR.split(name)[-1].strip("*• ") or name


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
        self._spent: dict[str, int] = {}  # pencere → orada verilen karar
        self._branch_hold = 0
        self._climbed_from: str | None = None  # denenen üst pencereden önceki ana pencere
        self._climb_backs = 0
        self._home_settled = False
        self._stale = 0  # yeni aday denemeden art arda verilen karar
        self._retreat_from: str | None = None  # verimsizlik BACK'inin yapıldığı pencere
        self.grid = CoordinateGrid(capabilities, explore)
        self.novelty = Novelty()
        self.keys = HardwareKeys()
        self.frontier: dict[
            str, int
        ] = {}  # ekran → son görüldüğünde denenmemiş (güvenli) gezinme adayı sayısı
        self.form_frontier: dict[str, int] = {}  # ekran → denenmemiş form adayı (navigation_first açıkken)
        self._plan: list[Action] = []
        self._goal: str | None = None
        self.goal_failures: dict[str, int] = {}
        self._blank_waits: dict[str, int] = {}  # ekran → art arda sonuçsuz kalan bekleme
        self._waited_on: str | None = None

    def on_device(self, device: DeviceInfo) -> None:
        self.grid.on_device(device)
        self.keys.on_device(device)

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

    def _wait_for_content(self, screen: ScreenState, candidates: list[Candidate]) -> Action | None:
        """Uygulamanın ekranı bomboşsa (yazı da denetim de yok) içerik beklenir (ADR 0073).

        Kalan adaylar yalnız döndürme ve BACK olur; ikisi de ekranı baştan açtırdığı için yavaş yüklenen
        uygulama hiç dolmuyordu. Bekleme `BLANK_WAIT_LIMIT` kez sonuçsuz kalırsa bu ekranda bırakılır."""
        here = screen.screen_hash
        if self._waited_on is not None:
            if self._waited_on == here:
                self._blank_waits[here] = self._blank_waits.get(here, 0) + 1
            else:
                self._blank_waits.pop(self._waited_on, None)  # bekleme işe yaradı
            self._waited_on = None
        if (
            not screen.is_target_app
            or any(c.action.type not in _RESTARTING for c in candidates)
            or any(e.text or e.content_desc for e in screen.elements)
            or self._blank_waits.get(here, 0) >= BLANK_WAIT_LIMIT
        ):
            return None
        self._waited_on = here
        return Action(action_id="", type=ActionType.WAIT, params={"ms": BLANK_WAIT_MS}, origin="explorer")

    # ------------------------------------------------------------ seçim
    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action | None:
        if not screen.tree_available:
            self._drop_plan()
            return self.grid.next_action(screen, graph, rng, budget)
        h = screen.screen_hash
        self._check_plan(h)
        window = ""
        if screen.is_target_app:
            window = window_key(screen.window_name) if screen.window_name else self._last_target_window
        if window:
            self.window_of[h] = window
            self._note_window(window)
            self._spent[window] = self._spent.get(window, 0) + 1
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
        candidates = with_sideways(h, candidates, graph)
        if (wait := self._wait_for_content(screen, candidates)) is not None:
            return wait
        if (
            Capability.HARDWARE_KEYS in self.capabilities
            and (press := self.keys.next_action(screen, window, self._spent.get(window, 0))) is not None
        ):
            return press
        safe = [c for c in candidates if not c.dangerous]
        if len(safe) > 1 and leaves_app(graph, h, BACK_SIG):
            safe = [c for c in safe if c.signature != BACK_SIG]  # (W9b) BACK burada uygulamayı kapatıyor
        safe = [c for c in safe if not keeps_leaving(graph, h, c.signature)] or safe
        risky = [c for c in candidates if c.dangerous]
        untried = [c for c in safe if c.signature != BACK_SIG and graph.tried_count(h, c.signature) == 0]
        if self.navigation_first:
            form_untried = [c for c in untried if c.tier >= FORM]
            untried = [c for c in untried if c.tier < FORM]
        else:
            form_untried = []
        self.frontier[h] = len(untried)
        self.form_frontier[h] = len(form_untried)

        self._climb(h, window, graph)
        if (step := self._leave_branch(h, window, graph)) is not None:
            return step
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
            chosen = rng.choice(self.novelty.freshest(h, window, untried)).action
            self.novelty.note(h, window, chosen)
            return chosen
        if window and Capability.LONG_PRESS in self.capabilities:
            allowed = [e for e in screen.elements if e.enabled and self.policy.classify(e) == "ok"]
            if (hold := self.novelty.hold(window, allowed)) is not None:
                self._stale = 0
                return hold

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

        if safe and self._only_guesses(screen, safe):  # gerisini ağaç bildirmiyor olabilir (ADR 0068)
            return self.grid.next_action(screen, graph, rng, budget)
        if self._nothing_to_tap(screen, candidates) and (
            self.grid.has_untried(screen, graph, [c.action for c in safe])
            or not (any(e.text for e in screen.elements) or graph.leads_elsewhere(h))
        ):  # (ADR 0090) kendi çizdiği ekran: bir tur dokunulur; yazısız ve gidilecek yer yoksa sürer
            return self.grid.next_action(screen, graph, rng, budget)

        goal = self._least_visited(h, graph)
        if goal is not None and (step := self._start_plan(goal, h, graph)) is not None:
            return step
        return self._least_tried(h, safe, graph, rng) if safe else None

    # ------------------------------------------------------------ yardımcılar
    @staticmethod
    def _nothing_to_tap(screen: ScreenState, candidates: list[Candidate]) -> bool:
        """Hedef uygulamanın ekranında dokunulacak, yazılacak ya da kaydırılacak hiçbir öğe bildirilmedi."""
        idle = {ActionType.ROTATE, ActionType.BACK, ActionType.LONG_PRESS}
        return screen.is_target_app and all(c.action.type in idle for c in candidates)

    @staticmethod
    def _only_guesses(screen: ScreenState, safe: list[Candidate]) -> bool:
        """Adayların hepsi sürücünün tahminle dokunulabilir saydığı yazılar mı?"""
        guesses = {e.locator.structural_path for e in screen.elements if e.attributes.get("tap_guess")}
        targets = [c.action.target for c in safe if c.signature != BACK_SIG]
        return bool(targets) and all(t is not None and t.structural_path in guesses for t in targets)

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
        full = self._full_branches()
        if full:
            rest = {s: n for s, n in frontier.items() if self.window_of.get(s, "") not in full}
            if any(n > 0 and self._usable(s) for s, n in rest.items()):
                frontier = rest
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
            self._home, self._climbed_from = window, None

    def _branch(self, window: str) -> str:
        """`window`'un ana pencereden ayrılan dalının ilk penceresi; ana pencere ve onu açanlar için ""."""
        home = self._home
        if home is None or window == home or self._opened(window, home):
            return ""
        seen = {window}
        while (opener := self._opener.get(window, "")) and opener != home and opener not in seen:
            window = opener
            seen.add(window)
        return window

    def _full_branches(self) -> set[str]:
        """Payı dolan dalların bütün pencereleri."""
        if not self.window_share or self._home is None:
            return set()
        members: dict[str, list[str]] = {}
        for window in self._spent:
            if root := self._branch(window):
                members.setdefault(root, []).append(window)
        limit = self.window_share
        return {w for ws in members.values() if sum(self._spent[w] for w in ws) > limit for w in ws}

    def _leave_branch(self, here: str, window: str, graph: ScreenGraphView) -> Action | None:
        """Payı dolan daldaysa ve başka yerde iş varsa çık: bilinen yol, yoksa BACK."""
        if self._branch_hold > 0:
            self._branch_hold -= 1
            return None
        full = self._full_branches()
        if not window or window not in full:
            return None
        elsewhere = {
            s
            for s, n in self.frontier.items()
            if n > 0 and s != here and self.window_of.get(s, "") not in full and self._usable(s)
        }
        if not elsewhere:
            return None
        self._branch_hold = BRANCH_HOLD
        reachable = graph.reachable(here)
        for _, _, goal in sorted(
            (dist, graph.visit_count(s), s) for s, dist in reachable.items() if s in elsewhere
        ):
            if (step := self._start_plan(goal, here, graph)) is not None:
                return step
        if Capability.BACK not in self.capabilities or leaves_app(graph, here, BACK_SIG):
            return None
        self._climb_backs += window == self._climbed_from
        return Action(action_id="", type=ActionType.BACK, origin="explorer")

    def _climb(self, here: str, window: str, graph: ScreenGraphView) -> None:
        """Ana pencere adayının payı doldu ve onu açan pencerede iş kaldıysa ana pencere o mu, dener."""
        if self._climbed_from is not None:
            if window == self._home:
                self._climbed_from, self._home_settled = None, True  # gerçekten dönüldü
            elif window == self._climbed_from and (
                self._climb_backs >= CLIMB_BACKS or leaves_app(graph, here, BACK_SIG)
            ):
                self._home, self._climbed_from, self._home_settled = self._climbed_from, None, True
            return
        home = self._home
        if self._home_settled or home is None or not self.window_share:
            return
        opener = self._opener.get(home, "")
        if not opener or not any(
            n > 0 and self.window_of.get(s) == opener and self._usable(s) for s, n in self.frontier.items()
        ):
            return
        spent = sum(n for w, n in self._spent.items() if w == home or self._opened(home, w))
        if spent > 2 * self.window_share:
            self._home, self._climbed_from, self._climb_backs = opener, home, 0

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
        if origin is not None and window == home:
            self._stale = 0
        if not self._plan and (self.frontier.get(here, 0) > 0 or self.form_frontier.get(here, 0) > 0):
            return None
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
        if Capability.BACK not in self.capabilities or leaves_app(graph, here, BACK_SIG):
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
