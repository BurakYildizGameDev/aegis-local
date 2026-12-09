"""Strateji kaydı: yapılandırmadaki ad (`explore.strategy`) → strateji fabrikası."""

from __future__ import annotations

from collections.abc import Callable

from aegis.core.models import Capability
from aegis.core.registry import Registry
from aegis.engine.strategies.base import ExplorationStrategy
from aegis.engine.strategies.random_walk import RandomWalk

StrategyFactory = Callable[[frozenset[Capability]], ExplorationStrategy]

STRATEGIES: Registry[StrategyFactory] = Registry("keşif stratejisi")
STRATEGIES.add(RandomWalk.name, RandomWalk)
