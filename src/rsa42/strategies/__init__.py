"""Pluggable meta-exploration strategies for polynomial selection.

Exposes the :class:`~rsa42.strategies.base.Strategy` interface and the baseline
implementations, plus a small registry so the CLI can select a strategy by name.
"""

from __future__ import annotations

from .base import Strategy
from .grid import GridStrategy
from .random import RandomStrategy

#: Name -> concrete strategy class, for CLI/driver lookup.
STRATEGIES: dict[str, type[Strategy]] = {
    GridStrategy.name: GridStrategy,
    RandomStrategy.name: RandomStrategy,
}

__all__ = ["Strategy", "GridStrategy", "RandomStrategy", "STRATEGIES"]
