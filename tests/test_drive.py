"""Unit tests for the CLI driver's job pump (:func:`rsa42.cli._drive`).

These exercise the concurrency / budget / observe-loop contract that keeps the
pipeline bounded and makes adaptive strategies actually work: proposals are
pulled lazily, at most ``concurrency`` jobs run at once, and each job's outcome
is observed *before* the strategy proposes the next one.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest

from rsa42.cli import _drive, _run_pipeline
from rsa42.models import JobStatus, PolyResult, PolySelectJob, RunOutcome
from rsa42.runner import PolyselectRunner
from rsa42.storage import Storage
from rsa42.strategies.base import Strategy


class _RecordingStrategy(Strategy):
    """Proposal source that logs the propose/observe event order."""

    name = "recording"

    def __init__(self, jobs: list[PolySelectJob], events: list[str]) -> None:
        self._jobs = iter(jobs)
        self._events = events

    def propose(self) -> Iterator[PolySelectJob]:
        for job in self._jobs:
            self._events.append("propose")
            yield job

    def observe(self, outcome: RunOutcome) -> None:
        self._events.append("observe")


class _FakeRunner(PolyselectRunner):
    """Counts peak concurrent executions to assert the pool is bounded."""

    def __init__(self) -> None:
        self.active = 0
        self.peak = 0

    async def run_stage1(self, job: PolySelectJob) -> RunOutcome:
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(0.02)
        self.active -= 1
        return RunOutcome(job_id=job.job_id, status=JobStatus.COMPLETED)


class _FakeStorage(Storage):
    def __init__(self) -> None:
        self.saved: list[str] = []

    def save_job(self, job: PolySelectJob, status: JobStatus = JobStatus.PENDING) -> None:
        self.saved.append(job.job_id)

    def save_outcome(self, outcome: RunOutcome) -> None:
        pass


def _job(i: int) -> PolySelectJob:
    return PolySelectJob(
        job_id=f"job-{i}",
        n="123",
        degree=4,
        p=2000,
        admin=i,
        admax=i + 1,
    )


@pytest.mark.asyncio
async def test_drive_bound_by_budget() -> None:
    """A finite strategy longer than the budget is truncated to it."""
    strategy = _RecordingStrategy([_job(i) for i in range(10)], [])
    runner = _FakeRunner()
    storage = _FakeStorage()
    outcomes = await _drive(strategy, runner, storage, budget=3, concurrency=2)
    assert len(outcomes) == 3
    assert {o.job_id for o in outcomes} == {"job-0", "job-1", "job-2"}
    assert sorted(storage.saved) == ["job-0", "job-1", "job-2"]


@pytest.mark.asyncio
async def test_drive_respects_concurrency_limit() -> None:
    """Never more than ``concurrency`` jobs execute simultaneously."""
    strategy = _RecordingStrategy([_job(i) for i in range(10)], [])
    runner = _FakeRunner()
    outcomes = await _drive(strategy, runner, _FakeStorage(), budget=10, concurrency=3)
    assert len(outcomes) == 10
    assert runner.peak <= 3


@pytest.mark.asyncio
async def test_drive_observes_before_next_proposal() -> None:
    """With concurrency=1 the event order is strictly propose, observe, ..."""
    events: list[str] = []
    strategy = _RecordingStrategy([_job(i) for i in range(5)], events)
    await _drive(strategy, _FakeRunner(), _FakeStorage(), budget=5, concurrency=1)
    propose = [i for i, e in enumerate(events) if e == "propose"]
    observe = [i for i, e in enumerate(events) if e == "observe"]
    # Every proposal after the first is preceded by an observation.
    assert len(propose) == 5
    assert len(observe) == 5
    for p, o in zip(propose[1:], observe, strict=False):
        assert p > o


@pytest.mark.asyncio
async def test_drive_handles_failing_job_without_crashing() -> None:
    """A runner raising on a job does not abort the loop."""

    class _Flaky(_FakeRunner):
        async def run_stage1(self, job: PolySelectJob) -> RunOutcome:
            # Pass on the first job, raise on the rest.
            if job.job_id == "job-0":
                return await super().run_stage1(job)
            raise RuntimeError("boom")

    strategy = _RecordingStrategy([_job(i) for i in range(3)], [])
    outcomes = await _drive(strategy, _Flaky(), _FakeStorage(), budget=3, concurrency=1)
    assert len(outcomes) == 3
    assert outcomes[1].status is JobStatus.FAILED
    assert "boom" in (outcomes[1].error or "")


# --- global root-optimization pipeline ----------------------------------------


class _StagedRunner(_FakeRunner):
    """Stage 1 yields one candidate per window with ``exp_E == admin``.

    Lower ``exp_E`` is better, so window ``i`` ranks ``i``-th. Root optimization
    records exactly which candidates it was handed and scores them.
    """

    def __init__(self) -> None:
        super().__init__()
        self.ropt_inputs: list[list[str]] = []

    async def run_stage1(self, job: PolySelectJob) -> RunOutcome:
        await asyncio.sleep(0.01)
        candidate = PolyResult(
            job_id=job.job_id,
            n=job.n,
            coeffs=[job.admin, 1],
            exp_e=float(job.admin),
            stage="size",
        )
        return RunOutcome(job_id=job.job_id, status=JobStatus.COMPLETED, results=[candidate])

    async def run_ropt(
        self,
        candidates: list[PolyResult],
        *,
        batch_id: str,
        threads: int | None = None,
        ropteffort: float | None = None,
        timeout_s: float | None = None,
    ) -> RunOutcome:
        self.ropt_inputs.append([c.job_id for c in candidates])
        results = [
            c.model_copy(update={"stage": "root", "murphy_e": 1.0 / (1.0 + (c.exp_e or 0.0))})
            for c in candidates
        ]
        return RunOutcome(job_id=batch_id, status=JobStatus.COMPLETED, results=results)


class _RecordingStorage(_FakeStorage):
    def __init__(self) -> None:
        super().__init__()
        self.results: list[PolyResult] = []

    def save_results(self, results: list[PolyResult]) -> None:
        self.results.extend(results)


@pytest.mark.asyncio
async def test_pipeline_root_optimizes_global_shortlist_by_exp_e() -> None:
    """Only the ``nrkeep`` lowest-exp_E candidates across all windows are root-optimized."""
    strategy = _RecordingStrategy([_job(i) for i in range(6)], [])
    runner = _StagedRunner()
    storage = _RecordingStorage()
    job_outcomes, ropt_outcomes = await _run_pipeline(
        strategy,
        runner,
        storage,
        budget=6,
        concurrency=2,
        nrkeep=3,
    )
    assert len(job_outcomes) == 6
    assert all(r.stage == "size" for o in job_outcomes for r in o.results)
    # Exactly the three best windows were root-optimized, spread over 2 batches.
    sent = sorted(job for batch in runner.ropt_inputs for job in batch)
    assert sent == ["job-0", "job-1", "job-2"]
    assert len(runner.ropt_inputs) == 2
    assert len(ropt_outcomes) == 2
    # Root-optimized results are persisted under their originating job ids.
    assert {r.job_id for r in storage.results} == {"job-0", "job-1", "job-2"}
    assert all(r.stage == "root" and r.murphy_e is not None for r in storage.results)


@pytest.mark.asyncio
async def test_pipeline_keeps_everything_when_nrkeep_is_zero() -> None:
    """``nrkeep <= 0`` disables the cut: every stage-1 candidate is root-optimized."""
    strategy = _RecordingStrategy([_job(i) for i in range(4)], [])
    runner = _StagedRunner()
    job_outcomes, ropt_outcomes = await _run_pipeline(
        strategy,
        runner,
        _RecordingStorage(),
        budget=4,
        concurrency=1,
        nrkeep=0,
    )
    assert len(job_outcomes) == 4
    assert len(ropt_outcomes) == 1
    assert sorted(runner.ropt_inputs[0]) == ["job-0", "job-1", "job-2", "job-3"]
