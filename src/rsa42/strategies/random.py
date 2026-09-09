"""Randomized-sampling baseline strategy.

Draws leading-coefficient windows uniformly at random from ``[admin, admax)``.
Unlike the grid sweep this is unbounded: it will keep proposing windows until
the driver stops consuming. A seed makes a run reproducible.
"""

from __future__ import annotations

import random
from collections.abc import Iterator

from ..models import PolySelectJob
from .base import Strategy


class RandomStrategy(Strategy):
    """Sample fixed-width windows uniformly at random across the range.

    Args:
        n: The integer to factor, as a decimal string.
        degree: Algebraic polynomial degree.
        p: Prime bound ``-P`` for the degree-1 coeff of ``g(x)`` (required).
        admin: Global lower bound of the leading-coefficient search range.
        admax: Global upper bound (exclusive) of the search range.
        window: Width of each sampled sub-range. Clipped to ``admax`` at the top.
        seed: Optional PRNG seed for reproducible runs.
        threads: Optional per-job worker-thread count.
        incr: Optional ``-incr`` for every job (see :class:`Strategy`).
        nq: Optional ``-nq`` for every job (see :class:`Strategy`).

    Raises:
        ValueError: If ``admax <= admin`` or ``window <= 0``.
    """

    name = "random"

    def __init__(
        self,
        n: str,
        degree: int,
        *,
        p: int,
        admin: int,
        admax: int,
        window: int,
        seed: int | None = None,
        threads: int | None = None,
        incr: int | None = None,
        nq: int | None = None,
    ) -> None:
        super().__init__(n, degree, p=p, threads=threads, incr=incr, nq=nq)
        if admax <= admin:
            raise ValueError(f"admax ({admax}) must exceed admin ({admin})")
        if window <= 0:
            raise ValueError(f"window ({window}) must be positive")
        self.admin = admin
        self.admax = admax
        self.window = window
        self._rng = random.Random(seed)

    def propose(self) -> Iterator[PolySelectJob]:
        """Yield randomly-placed windows indefinitely.

        Each proposal picks a uniform start in ``[admin, admax)`` and clips the
        window's upper bound to ``admax``.

        Returns:
            An unbounded iterator of :class:`PolySelectJob`; the driver bounds it.
        """
        while True:
            lo = self._rng.randrange(self.admin, self.admax)
            hi = min(lo + self.window, self.admax)
            yield self._make_job(admin=lo, admax=hi)
