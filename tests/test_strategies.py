"""Unit tests for the meta-exploration baseline strategies."""

from __future__ import annotations

from rsa42.models import PolySelectJob
from rsa42.strategies import GridStrategy, RandomStrategy


def _grid(admin: int = 0, admax: int = 1000, window: int = 250, **kwargs: object) -> GridStrategy:
    defaults: dict[str, object] = {"p": 2000, "n": "12345", "degree": 5}
    defaults.update(kwargs)
    return GridStrategy(admin=admin, admax=admax, window=window, **defaults)  # type: ignore[arg-type]


def test_grid_tiles_range_contiguously() -> None:
    strat = _grid(0, 1000, 250)
    jobs = list(strat.propose())
    assert isinstance(jobs[0], PolySelectJob)
    windows = [(j.admin, j.admax) for j in jobs]
    assert windows == [(0, 250), (250, 500), (500, 750), (750, 1000)]


def test_grid_clips_final_window() -> None:
    strat = _grid(0, 1000, 400)
    windows = [(j.admin, j.admax) for j in strat.propose()]
    assert windows == [(0, 400), (400, 800), (800, 1000)]


def test_grid_requires_valid_range() -> None:
    import pytest

    with pytest.raises(ValueError):
        _grid(100, 100, 10)
    with pytest.raises(ValueError):
        _grid(0, 1000, 0)


def test_grid_jobs_stamped_with_strategy_name() -> None:
    strat = _grid()
    assert all(j.strategy == "grid" for j in strat.propose())
    assert all(j.p == 2000 for j in strat.propose())


def test_random_is_boundless_but_reproducible() -> None:
    s1 = RandomStrategy("12345", 5, p=2000, admin=0, admax=1000, window=100, seed=42)
    s2 = RandomStrategy("12345", 5, p=2000, admin=0, admax=1000, window=100, seed=42)
    a = [(j.admin, j.admax) for j, _ in zip(s1.propose(), range(20), strict=False)]
    b = [(j.admin, j.admax) for j, _ in zip(s2.propose(), range(20), strict=False)]
    assert a == b  # same seed -> same sequence


def test_random_windows_within_range() -> None:
    import random

    strat = RandomStrategy(
        "12345", 5, p=2000, admin=0, admax=1000, window=100, seed=random.randrange(2**32)
    )
    for j, _ in zip(strat.propose(), range(30), strict=False):
        assert 0 <= j.admin < 1000
        assert j.admax <= 1000
