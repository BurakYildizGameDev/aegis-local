"""Strateji kaydı: yapılandırmadaki ad (`explore.strategy`) → strateji fabrikası."""

from __future__ import annotations

from collections.abc import Callable

from aegis.core.config import ExploreSection
from aegis.core.models import Capability
from aegis.core.registry import Registry
from aegis.engine.strategies.base import ExplorationStrategy
from aegis.engine.strategies.coordinate_grid import CoordinateGrid
from aegis.engine.strategies.random_walk import RandomWalk
from aegis.engine.strategies.unvisited_first import UnvisitedFirst
from aegis.engine.strategies.weighted_novelty import WeightedNovelty

StrategyFactory = Callable[[frozenset[Capability], ExploreSection], ExplorationStrategy]

STRATEGIES: Registry[StrategyFactory] = Registry("keşif stratejisi")
STRATEGIES.add(RandomWalk.name, RandomWalk)
STRATEGIES.add(UnvisitedFirst.name, UnvisitedFirst)
STRATEGIES.add(WeightedNovelty.name, WeightedNovelty)
STRATEGIES.add(CoordinateGrid.name, CoordinateGrid)
