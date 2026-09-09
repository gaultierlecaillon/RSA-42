"""Deterministic grid-sweep baseline strategy.

Partitions the leading-coefficient range ``[admin, admax)`` into fixed-width
windows and emits one job per window. This is the simplest exhaustive baseline:
it covers the whole range exactly once, in order, and is fully reproducible.
"""

from __future__ import annotations

from collections.abc import Iterator

from ..models import PolySelectJob
from .base import Strategy


class GridStrategy(Strategy):
    """Sweep ``[admin, admax)`` in fixed-width windows.

    Args:
        n: The integer to factor, as a decimal string.
        degree: Algebraic polynomial degree.
        p: Prime bound ``-P`` for the degree-1 coeff of ``g(x)`` (required).
        admin: Global lower bound of the leading-coefficient search range.
        admax: Global upper bound (exclusive) of the search range.
        window: Width of each per-job sub-range. The final window is clipped to
            ``admax`` so the sweep never overshoots.
        threads: Optional per-job worker-thread count.
        incr: Optional ``-incr`` for every job (see :class:`Strategy`).
        nq: Optional ``-nq`` for every job (see :class:`Strategy`).

    Raises:
        ValueError: If ``admax <= admin`` or ``window <= 0``.
    """

    name = "grid"

    def __init__(
        self,
        n: str,
        degree: int,
        *,
        p: int,
        admin: int,
        admax: int,
        window: int,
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

    def propose(self) -> Iterator[PolySelectJob]:
        """Yield one job per fixed-width window across the range.

        Returns:
            A finite iterator of :class:`PolySelectJob` tiling ``[admin, admax)``.
        """
        lo = self.admin
        while lo < self.admax:
            hi = min(lo + self.window, self.admax)
            yield self._make_job(admin=lo, admax=hi)
            lo = hi
