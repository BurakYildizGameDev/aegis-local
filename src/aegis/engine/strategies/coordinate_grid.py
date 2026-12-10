"""`coordinate_grid` — TDD-1 §7.3: ağaçsız ekranlar (canvas, oyun, Flutter/Unity yüzeyi).

Ekran `rows × cols` hücreye bölünür; hücre merkezlerine dokunulur. Denenmemiş hücreler önce, sonra
en az denenenler. Üst %8 (durum çubuğu / bildirim çekmecesi) ızgaraya girmez. Ekran kimliği bu
durumda ekran görüntüsünün algısal hash'idir (orkestratör `image_hash.average_hash` ile üretir).
"""

from __future__ import annotations

import random
from typing import ClassVar

from aegis.core.config import ExploreSection, GridConfig
from aegis.core.models import Action, ActionType, Bounds, Capability, DeviceInfo, Locator, ScreenState
from aegis.engine.screen_graph import action_signature
from aegis.engine.strategies.base import BudgetView, ExplorationStrategy, ScreenGraphView

TOP_MARGIN = 0.08
DEFAULT_SIZE = (1080, 2400)


class CoordinateGrid(ExplorationStrategy):
    name: ClassVar[str] = "coordinate_grid"

    def __init__(self, capabilities: frozenset[Capability], explore: ExploreSection | None = None) -> None:
        grid = explore.grid if explore else GridConfig()
        self.rows = grid.rows
        self.cols = grid.cols
        self.size = DEFAULT_SIZE
        self._can_back = Capability.BACK in capabilities

    def on_device(self, device: DeviceInfo) -> None:
        self.size = (device.screen_width, device.screen_height)

    def cells(self) -> list[tuple[str, Bounds]]:
        width, height = self.size
        top = int(height * TOP_MARGIN)
        cell_w = width / self.cols
        cell_h = (height - top) / self.rows
        out = []
        for r in range(self.rows):
            for c in range(self.cols):
                bounds = Bounds(
                    x1=int(c * cell_w),
                    y1=int(top + r * cell_h),
                    x2=int((c + 1) * cell_w),
                    y2=int(top + (r + 1) * cell_h),
                )
                out.append((f"grid/{r}/{c}", bounds))
        return out

    def actions(self) -> list[Action]:
        return [
            Action(
                action_id="",
                type=ActionType.TAP,
                target=Locator(class_name="grid", structural_path=path, bounds=bounds),
                origin="explorer",
            )
            for path, bounds in self.cells()
        ]

    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action | None:
        actions = self.actions()
        if self._can_back:
            actions.append(Action(action_id="", type=ActionType.BACK, origin="explorer"))
        if not actions:
            return None
        h = screen.screen_hash

        def score(action: Action) -> int:
            sig = action_signature(action)
            return (
                graph.tried_count(h, sig)
                + 3 * graph.faulty_count(h, sig)
                + (1 if action.type is ActionType.BACK else 0)
            )

        best = min(score(a) for a in actions)
        return rng.choice([a for a in actions if score(a) == best])
