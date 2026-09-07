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

from rsa42.cli import _drive
from rsa42.models import JobStatus, PolySelectJob, RunOutcome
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

    async def run_job(self, job: PolySelectJob) -> RunOutcome:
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
        async def run_job(self, job: PolySelectJob) -> RunOutcome:
            # Pass on the first job, raise on the rest.
            if job.job_id == "job-0":
                return await super().run_job(job)
            raise RuntimeError("boom")

    strategy = _RecordingStrategy([_job(i) for i in range(3)], [])
    outcomes = await _drive(strategy, _Flaky(), _FakeStorage(), budget=3, concurrency=1)
    assert len(outcomes) == 3
    assert outcomes[1].status is JobStatus.FAILED
    assert "boom" in (outcomes[1].error or "")
