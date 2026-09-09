"""Pluggable meta-exploration strategy interface.

A *strategy* decides how the coefficient search space is sampled: it emits a
stream of :class:`~rsa42.models.PolySelectJob` objects and is given the
:class:`~rsa42.models.RunOutcome` of each completed job so adaptive strategies
can steer subsequent proposals toward higher Murphy's E.

The interface is deliberately minimal and fully decoupled from execution
(:mod:`rsa42.runner`) and persistence (:mod:`rsa42.storage`): a strategy never
spawns a process or touches the database. The driver (the CLI) owns that wiring
and simply pumps jobs from a strategy into the runner and feeds results back.

Contract:
    * :meth:`propose` yields jobs. It may be a finite generator (grid) or an
      unbounded one (random / adaptive); the driver bounds execution by a job
      budget or wall-clock, not the strategy.
    * :meth:`observe` is called once per completed job. Stateless strategies can
      ignore it; adaptive strategies update their internal model here.
"""

from __future__ import annotations

import abc
import uuid
from collections.abc import Iterator

from ..models import PolySelectJob, RunOutcome


class Strategy(abc.ABC):
    """Base class for coefficient-space exploration strategies.

    Args:
        n: The integer to factor, as a decimal string.
        degree: Algebraic polynomial degree used for every proposed job.
        p: Prime bound ``-P`` for the degree-1 coeff of ``g(x)`` — a required
            ``polyselect`` parameter (Phase 1), stamped onto every proposed job.
        threads: Optional per-job worker-thread count passed through to jobs.
        incr: Optional leading-coefficient increment (``-incr``) stamped onto
            every job; ``None`` leaves ``polyselect``'s default (60).
        nq: Optional number of special-q's per ``ad`` (``-nq``) stamped onto
            every job; ``None`` leaves ``polyselect``'s default (1000).
            CADO-NFS's parameter files use 64 at c60/c70 and 256 at c90.
    """

    #: Human-readable strategy name, stamped onto proposed jobs for provenance.
    name: str = "base"

    def __init__(
        self,
        n: str,
        degree: int,
        *,
        p: int,
        threads: int | None = None,
        incr: int | None = None,
        nq: int | None = None,
    ) -> None:
        self.n = n
        self.degree = degree
        self.p = p
        self.threads = threads
        self.incr = incr
        self.nq = nq

    @abc.abstractmethod
    def propose(self) -> Iterator[PolySelectJob]:
        """Yield jobs to execute.

        Returns:
            An iterator of :class:`PolySelectJob`. May be finite or unbounded;
            the driver decides how many to consume.
        """
        raise NotImplementedError

    def observe(self, outcome: RunOutcome) -> None:
        """Incorporate a completed job's outcome.

        The default implementation is a no-op, suitable for stateless strategies.
        Adaptive strategies override this to update their sampling model.

        Args:
            outcome: Terminal outcome of a previously proposed job.
        """
        return None

    def _make_job(self, admin: int, admax: int, **extra: object) -> PolySelectJob:
        """Construct a job over ``[admin, admax)`` with a fresh unique id.

        Args:
            admin: Lower bound of the leading-coefficient search window.
            admax: Upper bound of the leading-coefficient search window.
            **extra: Optional overrides forwarded to :class:`PolySelectJob`
                (e.g. ``incr``, ``nq``, ``timeout_s``).

        Returns:
            A validated :class:`PolySelectJob` tagged with this strategy's name.
        """
        fields: dict[str, object] = {"incr": self.incr, "nq": self.nq}
        fields.update(extra)
        return PolySelectJob(
            job_id=uuid.uuid4().hex,
            n=self.n,
            degree=self.degree,
            p=self.p,
            admin=admin,
            admax=admax,
            threads=self.threads,
            strategy=self.name,
            **fields,  # type: ignore[arg-type]
        )
