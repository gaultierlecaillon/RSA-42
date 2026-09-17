"""Pydantic schemas shared across the harness.

These models are the contract between the execution layer (:mod:`rsa42.runner`),
the extraction layer (:mod:`rsa42.parser`), the persistence layer
(:mod:`rsa42.storage`), and the exploration strategies. They carry no behavior
beyond validation so that each layer stays decoupled.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


def _utcnow() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class JobStatus(StrEnum):
    """Lifecycle status of a polynomial-selection job."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    TIMEOUT = "timeout"
    FAILED = "failed"


class PolySelectJob(BaseModel):
    """A single polynomial-selection unit of work.

    A job describes one invocation of the two-stage pipeline for a given ``N``
    over a coefficient search window. Strategies emit these; the runner consumes
    them.

    Attributes:
        job_id: Stable unique identifier (also used as the scratch subdir name).
        n: The integer to be factored, as a decimal string (RSA-sized, so it
            exceeds native int ranges in other languages; kept as ``str`` to
            avoid any lossy conversion at the boundaries).
        degree: Algebraic polynomial degree (``-d``).
        p: Prime bound for the degree-1 coefficient of ``g(x)`` (``-P``): the
            leading coeff of ``g`` has two prime factors in ``[P, 2P]``. This is
            a required ``polyselect`` parameter (confirmed in Phase 1 against the
            pinned build); a run fails without it.
        admin: Lower bound of the leading-coefficient search range (``-admin``).
        admax: Upper bound of the leading-coefficient search range (``-admax``).
        incr: Increment / ``ad`` step (``-incr``); optional.
        nq: Number of special-q's to consider (``-nq``); optional.
        ropteffort: Root-sieve effort for stage-2 ``polyselect_ropt``
            (``-ropteffort``); optional. A float, as in CADO-NFS's parameter
            files (e.g. ``0.1`` for c60, ``0.2`` for c90).
        threads: Worker threads for the stage (``-t``); optional.
        timeout_s: Per-stage wall-clock timeout override; falls back to the
            configured default when unset.
        strategy: Name of the strategy that produced this job (provenance).
        extra_args: Escape hatch for additional raw CLI flags.
    """

    job_id: str
    n: str
    degree: int = Field(ge=1)
    p: int = Field(ge=1)
    admin: int = Field(ge=0)
    admax: int = Field(ge=0)
    incr: int | None = None
    nq: int | None = None
    ropteffort: float | None = None
    threads: int | None = None
    timeout_s: float | None = None
    strategy: str | None = None
    extra_args: dict[str, str] = Field(default_factory=dict)


class PolyResult(BaseModel):
    """Parsed metrics for one candidate polynomial.

    Produced by :mod:`rsa42.parser` from raw stage output and persisted by
    :mod:`rsa42.storage`. ``murphy_e`` is the primary optimization target.

    Attributes:
        job_id: Identifier of the job this result belongs to.
        n: The factored integer (decimal string), echoed for self-contained rows.
        coeffs: Algebraic polynomial coefficients ``c0..cN`` (index == power).
        y0: Linear polynomial constant term ``Y0``.
        y1: Linear polynomial leading term ``Y1``.
        skew: Optimal skewness.
        lognorm: Log-2 norm of the polynomial.
        alpha: Alpha value (root property contribution).
        exp_e: Expected E value reported by size optimization (stage-1 metric,
            ``exp_E`` in CADO-NFS output). Present on size-optimized polynomials.
        e: The ``E`` value reported alongside root optimization (stage-2
            ``E`` in the ``# side 1 ...`` comment). Distinct from Murphy's E.
        murphy_e: Murphy's E score — the quantity strategies maximize. Only
            emitted by stage-2 root optimization.
        stage: Which pipeline stage produced this ("size" or "root").
        index: Position of this polynomial in the CADO-NFS output, taken from
            the ``### root-optimized polynomial K ###`` header (0-based, equal
            to the input polynomial's position in the ``-inputpolys`` file).
            Transient: used by the runner to attribute root-optimized results
            to their originating job; not persisted.
        raw: The raw text block this result was parsed from (for audit).
        created_at: Parse/ingest timestamp (UTC).
    """

    job_id: str
    n: str
    coeffs: list[int] = Field(default_factory=list)
    y0: int | None = None
    y1: int | None = None
    skew: float | None = None
    lognorm: float | None = None
    alpha: float | None = None
    exp_e: float | None = None
    e: float | None = None
    murphy_e: float | None = None
    stage: str | None = None
    index: int | None = None
    raw: str | None = None
    created_at: datetime = Field(default_factory=_utcnow)


class RunOutcome(BaseModel):
    """Result of executing a job through the runner.

    Bundles the process-level outcome with any parsed polynomials, keeping the
    execution result distinct from the extracted metrics.

    Attributes:
        job_id: Identifier of the executed job.
        status: Terminal :class:`JobStatus`.
        returncode: Final subprocess exit code (``None`` if killed/timed out).
        duration_s: Wall-clock execution time in seconds.
        cpu_s: CPU seconds (user + system) consumed by the child process tree,
            as reported by the kernel's rusage via the GNU ``time`` wrapper.
            This is the authoritative cost figure: every budget in
            ``doc/workplan.md`` is in core-seconds, and wall time undercounts a
            multi-threaded ``polyselect`` by roughly the thread count. ``None``
            when the wrapper was unavailable or the process could not be
            accounted (e.g. killed before the wrapper reported).
        cado_cpu_s: CPU seconds as self-reported by CADO-NFS on its
            ``# Stat: total phase took Xs`` line (``CLOCK_PROCESS_CPUTIME_ID``).
            Only present on a clean exit. Kept as a cross-check for ``cpu_s``;
            the two should agree to within process start-up overhead.
        results: Polynomials parsed from the run (best-first is not guaranteed;
            callers select by ``murphy_e``).
        stdout: Captured standard output.
        stderr: Captured standard error.
        error: Human-readable failure detail when ``status`` is not COMPLETED.
    """

    job_id: str
    status: JobStatus
    returncode: int | None = None
    duration_s: float | None = None
    cpu_s: float | None = None
    cado_cpu_s: float | None = None
    results: list[PolyResult] = Field(default_factory=list)
    stdout: str | None = None
    stderr: str | None = None
    error: str | None = None

    @property
    def best(self) -> PolyResult | None:
        """Return the parsed result with the highest Murphy's E, if any."""
        scored = [r for r in self.results if r.murphy_e is not None]
        if not scored:
            return None
        return max(scored, key=lambda r: r.murphy_e if r.murphy_e is not None else 0.0)


class SuiteNumber(BaseModel):
    """One benchmark composite, with everything needed to reproduce it.

    Numbers are identified by id throughout the plan ("c110-2 regressed"), so
    the id is stable and carries the size. ``n``, ``p`` and ``q`` are decimal
    strings for the same reason as :attr:`PolySelectJob.n`: they exceed native
    integer ranges and must survive a JSON round trip losslessly.

    Attributes:
        id: Stable identifier, ``c<digits>-<index>`` (e.g. ``c110-2``).
        digits: Decimal length of ``n``, exact by construction.
        seed: Seed string that regenerates this exact number.
        n: The composite to factor.
        p: Smaller prime factor.
        q: Larger prime factor.
    """

    id: str
    digits: int
    seed: str
    n: str
    p: str
    q: str


class Suite(BaseModel):
    """A named, reproducible set of benchmark numbers.

    Deliberately carries no timestamp or host information: regenerating a suite
    from its ``master_seed`` must reproduce the committed file byte for byte,
    which is what makes the seeds a real reproducibility claim rather than a
    decorative one.

    Attributes:
        name: Suite name (``calibration``, ``train``, ``holdout``, ...).
        generator: Tag of the algorithm that derived the numbers, so a change
            to the derivation is visible rather than silent.
        master_seed: Root seed from which every member's seed is derived.
        numbers: The members, ordered by size then index.
    """

    name: str
    generator: str
    master_seed: str
    numbers: list[SuiteNumber] = Field(default_factory=list)
