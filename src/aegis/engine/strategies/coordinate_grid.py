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
from aegis.engine.strategies.base import BudgetView, ExplorationStrategy, ScreenGraphView, leaves_app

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
        actions = self.actions(screen.viewport)
        h = screen.screen_hash
        # (W9b) Bu ekranda BACK daha önce uygulamayı kapattıysa ızgara hücreleri varken seçilmez.
        if self._can_back and not (actions and leaves_app(graph, h, "back")):
            actions.append(Action(action_id="", type=ActionType.BACK, origin="explorer"))
        if not actions:
            return None

        def score(action: Action) -> int:
            sig = action_signature(action)
            return (
                graph.tried_count(h, sig)
                + 3 * graph.faulty_count(h, sig)
                + (1 if action.type is ActionType.BACK else 0)
            )

        best = min(score(a) for a in actions)
        return rng.choice([a for a in actions if score(a) == best])
