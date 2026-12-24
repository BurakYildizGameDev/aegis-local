"""`coordinate_grid` — TDD-1 §7.3: ağaçsız ekranlar (canvas, oyun, Flutter/Unity yüzeyi).

Ekran `rows × cols` hücreye bölünür; hücre merkezlerine dokunulur. Denenmemiş hücreler önce, sonra
en az denenenler. Üst %8 (durum çubuğu / bildirim çekmecesi) ızgaraya girmez. Ekran kimliği bu
durumda ekran görüntüsünden çıkarılır (`engine.visual_screen`).

(Faz 22a) Ekranda öğe varsa önce onlara dokunulur: ağacın verdiği küçük düğmeler, görüntüden bulunan bölgeler.
Hepsi denenince geri dönülür, sonra bölgesiz hücreler denenir. Ölçüldü (Puzzles): sistem oyun ekranında
6-8 düğme veriyordu, hiçbiri kullanılmıyor, aksiyonların %38-80'i tek oyunun tahtasına gidiyordu.

Bir pencerede art arda en çok `VISIT_ACTIONS` karar verilir, sonra geri dönülür. Yeni ekran çıkarmayan
ziyaretten sonra hak yarıya iner. Ölçüldü (koşu 51639354222): bu sınır yokken canlı kamera ekranı 63, tek bir
sudoku tahtası 190 aksiyon aldı.

(ADR 0059) Dokunmatik cihazda uygulamanın ağaçsız ekranında dört yöne sürükleme ve bulunan bölgelere basılı
tutma da denenir. İkisi de görünen yerlere bir kez dokunulduktan ve geri dönüş denendikten sonra gelir.
"""

from __future__ import annotations

import random
from typing import ClassVar

from aegis.core.config import ExploreSection, GridConfig
from aegis.core.models import Action, ActionType, Bounds, Capability, DeviceInfo, Locator, ScreenState
from aegis.engine.screen_graph import action_signature
from aegis.engine.strategies.base import (
    BudgetView,
    ExplorationStrategy,
    ScreenGraphView,
    leaves_app,
    traps_back,
)
from aegis.engine.strategies.candidates import ActionPolicy, build_candidates

TOP_MARGIN = 0.08
DEFAULT_SIZE = (1080, 2400)
VISIT_ACTIONS = 16
DRAG_COST = 0.75  # görünen yerlerden (0) ve geri dönüşten (0,5) sonra, yeniden dokunmaktan (1) önce
GESTURES = ("left", "right", "up", "down")
TOUCH_PLATFORMS = frozenset({"android", "ios"})  # Windows'ta fareyle sürüklemek pencereyi taşıyabilir
VISIT_MIN = 6  # verimsiz pencerenin hakkı bunun altına inmez


class CoordinateGrid(ExplorationStrategy):
    name: ClassVar[str] = "coordinate_grid"

    def __init__(self, capabilities: frozenset[Capability], explore: ExploreSection | None = None) -> None:
        grid = explore.grid if explore else GridConfig()
        self.rows = grid.rows
        self.cols = grid.cols
        self.size = DEFAULT_SIZE
        self._can_back = Capability.BACK in capabilities
        self._capabilities = capabilities
        self._policy = ActionPolicy.from_config(explore)
        self._touch = False  # cihaz bildirilene kadar hareket yapılmaz
        self._place: tuple[str, str] | None = None  # bulunulan pencere
        self._streak = 0  # bu ziyarette verilen karar
        self._productive = False  # bu ziyarette ilk kez görülen ekran oldu mu
        self._seen: set[str] = set()
        self._allowed: dict[tuple[str, str], int] = {}  # pencere → sonraki ziyaretin hakkı

    def on_device(self, device: DeviceInfo) -> None:
        self.size = (device.screen_width, device.screen_height)
        self._touch = str(device.platform) in TOUCH_PLATFORMS

    def cells(self, viewport: Bounds | None = None) -> list[tuple[str, Bounds]]:
        if viewport is None:
            x0, y0 = 0, int(self.size[1] * TOP_MARGIN)
            x1, y1 = self.size[0], self.size[1]
        else:
            x0, y0, x1, y1 = viewport.x1, viewport.y1, viewport.x2, viewport.y2
        width, height = x1 - x0, y1 - y0
        cell_w = width / self.cols
        cell_h = height / self.rows
        out = []
        for r in range(self.rows):
            for c in range(self.cols):
                bounds = Bounds(
                    x1=x0 + int(c * cell_w),
                    y1=y0 + int(r * cell_h),
                    x2=x0 + int((c + 1) * cell_w),
                    y2=y0 + int((r + 1) * cell_h),
                )
                out.append((f"grid/{r}/{c}", bounds))
        return out

    def actions(self, viewport: Bounds | None = None) -> list[Action]:
        return [
            Action(
                action_id="",
                type=ActionType.TAP,
                target=Locator(class_name="grid", structural_path=path, bounds=bounds),
                origin="explorer",
            )
            for path, bounds in self.cells(viewport)
        ]

    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action | None:
        candidates = build_candidates(screen, self._capabilities, self._policy, rng, include_back=False)
        known = [c.action for c in candidates if not c.dangerous]
        covered = [a.target.bounds.center for a in known if a.target is not None]
        cells = [
            a
            for a in self.actions(screen.viewport)
            if a.target is not None and not any(_inside(point, a.target.bounds) for point in covered)
        ]
        swipes, holds = self._gestures(screen, known)
        actions = known + swipes + holds + cells
        late = {action_signature(a) for a in holds + cells} if known else set()
        h = screen.screen_hash
        # (W9b) Bu ekranda BACK daha önce uygulamayı kapattıysa ızgara hücreleri varken seçilmez.
        if self._can_back and not (actions and leaves_app(graph, h, "back")):
            back_action = Action(action_id="", type=ActionType.BACK, origin="explorer")
            if self._visit_over(screen) and not traps_back(graph, h, action_signature(back_action)):
                return back_action
            actions.append(back_action)
        if not actions:
            return None

        drags = {action_signature(a) for a in swipes} if known else set()
        back = 0.5 if known else 1  # görünen yerler bir kez denendiyse körlemesine dokunmadan önce dön

        def score(action: Action) -> float:
            sig = action_signature(action)
            return (
                graph.tried_count(h, sig)
                + 3 * graph.faulty_count(h, sig)
                + (back if action.type is ActionType.BACK else 0)
                + (1 if sig in late else 0)
                + (DRAG_COST if sig in drags else 0)
            )

        best = min(score(a) for a in actions)
        return rng.choice([a for a in actions if score(a) == best])

    def _gestures(self, screen: ScreenState, known: list[Action]) -> tuple[list[Action], list[Action]]:
        """Sürüklemeler ve bulunan yerlere basılı tutmalar; yalnız test edilen uygulamanın ekranında."""
        if not self._touch or not screen.is_target_app:
            return [], []
        swipes = [
            Action(action_id="", type=ActionType.SWIPE, params={"direction": way}, origin="explorer")
            for way in GESTURES
            if Capability.SWIPE in self._capabilities
        ]
        holds = [
            Action(action_id="", type=ActionType.LONG_PRESS, target=a.target, origin="explorer")
            for a in known
            if a.type is ActionType.TAP and Capability.LONG_PRESS in self._capabilities
        ]
        return swipes, holds

    def _visit_over(self, screen: ScreenState) -> bool:
        """Bu pencerede yeterince kalındı mı? Doğruysa ziyaret kapanır, sonrakinin hakkı belirlenir."""
        place = (screen.foreground_app, screen.window_name)
        if place != self._place:
            self._place, self._streak, self._productive = place, 0, False
        if screen.screen_hash not in self._seen:
            self._seen.add(screen.screen_hash)
            self._productive = True
        allowed = self._allowed.get(place, VISIT_ACTIONS)
        self._streak += 1
        if self._streak <= allowed:
            return False
        self._allowed[place] = VISIT_ACTIONS if self._productive else max(VISIT_MIN, allowed // 2)
        self._streak, self._productive = 0, False
        return True


def _inside(point: tuple[int, int], bounds: Bounds) -> bool:
    return bounds.x1 <= point[0] < bounds.x2 and bounds.y1 <= point[1] < bounds.y2
