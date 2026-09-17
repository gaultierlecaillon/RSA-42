"""Unit tests for the async execution layer :mod:`rsa42.runner`.

The runner's contract is that a single job never crashes the loop: timeouts and
non-zero exits are folded into a terminal :class:`RunOutcome`, and per-run
scratch is always cleaned up.

Three kinds of coverage:

* **argv construction and rusage parsing** — pure, runs on every platform.
* **real subprocess orchestration** — spawn/timeout/kill/cleanup, exercised
  against tiny POSIX shims. The harness is Linux/WSL-only (per PLAN.md), so
  these are skipped on non-POSIX platforms via ``@posix_only``.
* **CPU accounting** — additionally needs a GNU ``time`` on the box, so those
  tests skip themselves when :func:`rsa42.runner._gnu_time` finds none.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

from rsa42.config import Settings
from rsa42.models import JobStatus, PolyResult, PolySelectJob
from rsa42.runner import PolyselectRunner, Stage2Mode, _gnu_time, parse_rusage

POSIX = sys.platform != "win32"
posix_only = pytest.mark.skipif(
    not POSIX, reason="subprocess shims require POSIX shebang execution"
)
needs_gnu_time = pytest.mark.skipif(
    _gnu_time() is None, reason="no GNU `time` wrapper available to measure CPU"
)


def _settings(tmp_path: Path) -> Settings:
    os.environ["CADO_BIN_DIR"] = str(tmp_path)
    os.environ["DB_PATH"] = str(tmp_path / "rsa42.db")
    os.environ["WORK_DIR"] = str(tmp_path / "work")
    return Settings()


def _runner(tmp_path: Path) -> PolyselectRunner:
    s = _settings(tmp_path)
    s.ensure_dirs()
    return PolyselectRunner(s)


def _shim(bin_dir: Path, name: str, body: str) -> None:
    (bin_dir / name).write_text(f"#!{sys.executable}\n{body}\n", encoding="utf-8")
    (bin_dir / name).chmod(0o755)


def _job(job_id: str = "j", timeout_s: float | None = None) -> PolySelectJob:
    return PolySelectJob(
        job_id=job_id,
        n="123",
        degree=4,
        p=2000,
        admin=0,
        admax=10,
        timeout_s=timeout_s,
    )


# --- argv construction (cross-platform) --------------------------------------


def test_stage1_argv_orders_flags(tmp_path: Path) -> None:
    runner = _runner(tmp_path)
    argv = runner._stage1_argv(_job(), tmp_path)
    assert argv[0].endswith("polyselect")
    assert argv[1:5] == ["-n", "123", "-degree", "4"]
    assert "-P" in argv and "2000" in argv
    assert "-admin" in argv and "0" in argv
    assert "-admax" in argv and "10" in argv


def test_stage2_standalone_argv(tmp_path: Path) -> None:
    runner = _runner(tmp_path)
    runner.stage2_mode = Stage2Mode.STANDALONE
    argv = runner._stage2_argv(tmp_path / "in.poly", threads=4, ropteffort=5)
    assert argv[0].endswith("polyselect_ropt")
    assert argv[-2:] == ["-inputpolys", str(tmp_path / "in.poly")]
    assert "-t" in argv and "4" in argv
    assert "-ropteffort" in argv and "5" in argv


def test_stage2_flag_and_python_forms(tmp_path: Path) -> None:
    runner = _runner(tmp_path)
    for mode, first in [
        (Stage2Mode.FLAG, "polyselect"),  # unified binary with --ropt
        (Stage2Mode.PYTHON, "python3"),  # interpreter + python wrapper
    ]:
        runner.stage2_mode = mode
        runner.stage2_bin = "polyselect_ropt.py"
        argv = runner._stage2_argv(tmp_path / "in.poly")
        assert first in argv[0]
        assert "--ropt" in argv if mode is Stage2Mode.FLAG else True
        assert argv[-2:] == ["-inputpolys", str(tmp_path / "in.poly")]


# --- rusage parsing (cross-platform) -----------------------------------------


def test_parse_rusage_sums_user_and_system() -> None:
    """``-f '%U %S'`` yields two numbers; the budget figure is their sum."""
    assert parse_rusage("12.34 5.66\n") == pytest.approx(18.0)
    assert parse_rusage("0.00 0.00\n") == pytest.approx(0.0)


def test_parse_rusage_skips_gnu_times_own_diagnostics() -> None:
    """GNU ``time`` prepends a status line to the same file on a bad exit.

    Reading the first line would then parse nothing (or worse, a status code) as
    CPU seconds, so the timing line is found by shape from the end.
    """
    assert parse_rusage("Command exited with non-zero status 3\n1.50 0.50\n") == pytest.approx(2.0)
    assert parse_rusage("Command terminated by signal 9\n0.25 0.75\n") == pytest.approx(1.0)


def test_parse_rusage_absent_is_unaccounted_not_zero() -> None:
    """No timing line means unknown cost; a zero here would understate a budget."""
    assert parse_rusage("") is None
    assert parse_rusage("Command exited with non-zero status 127\n") is None
    assert parse_rusage("total 1.5\n") is None


# --- real subprocess orchestration (POSIX only) ------------------------------


def _candidate(job_id: str, c0: int) -> PolyResult:
    return PolyResult(
        job_id=job_id, n="1", coeffs=[c0, 1], y0=1, y1=1, exp_e=float(c0), stage="size"
    )


@posix_only
@pytest.mark.asyncio
async def test_stage1_timeout_kills_process_and_cleans_scratch(tmp_path: Path) -> None:
    """A stage-1 job that outlives its timeout is killed and scratch is removed."""
    bin_dir = tmp_path
    _shim(bin_dir, "polyselect", "import time; time.sleep(60)")

    runner = _runner(tmp_path)
    outcome = await runner.run_stage1(_job("long", timeout_s=0.5))
    assert outcome.status is JobStatus.TIMEOUT
    assert outcome.returncode is None
    assert "stage-1 timed out" in (outcome.error or "")
    assert not (tmp_path / "work" / "long").exists()
    assert (tmp_path / "work").exists()


@posix_only
@pytest.mark.asyncio
async def test_stage1_success_parses_size_candidates(tmp_path: Path) -> None:
    """A clean stage-1 run yields size-optimized candidates scored by exp_E."""
    bin_dir = tmp_path
    _shim(
        bin_dir,
        "polyselect",
        "print('n: 1\\nY0: 1\\nY1: 1\\nc0: 1\\nc1: 1\\n"
        "# exp_E 14.45, lognorm 17.61, skew 610.22, 2 rroots\\n')",
    )

    runner = _runner(tmp_path)
    outcome = await runner.run_stage1(_job("s1", timeout_s=5))
    assert outcome.status is JobStatus.COMPLETED
    assert outcome.returncode == 0
    assert len(outcome.results) == 1
    assert outcome.results[0].stage == "size"
    assert outcome.results[0].exp_e == pytest.approx(14.45)
    assert outcome.results[0].murphy_e is None
    assert not (tmp_path / "work" / "s1").exists()


@posix_only
@pytest.mark.asyncio
async def test_ropt_failure_folded_and_scratch_cleaned(tmp_path: Path) -> None:
    """A failing root-optimization batch is a FAILED outcome, never an exception."""
    bin_dir = tmp_path
    _shim(bin_dir, "polyselect_ropt", "import sys; sys.exit(3)")

    runner = _runner(tmp_path)
    outcome = await runner.run_ropt([_candidate("j", 7)], batch_id="b1", timeout_s=5)
    assert outcome.status is JobStatus.FAILED
    assert outcome.returncode == 3
    assert "stage-2 exited with code 3" in (outcome.error or "")
    assert not (tmp_path / "work" / "b1").exists()


@posix_only
@pytest.mark.asyncio
async def test_ropt_success_attributes_results_to_origin_job(tmp_path: Path) -> None:
    """Root-optimized blocks are traced back to the job that produced their input.

    The shim emits the two output blocks in *reverse* order (as the real binary
    may, since it processes inputs in parallel); attribution must follow the
    ``### root-optimized polynomial K ###`` index, not the output order.
    """
    bin_dir = tmp_path
    block = (
        "### root-optimized polynomial {k} ###\\n"
        "n: 1\\nY0: 1\\nY1: 1\\nc0: {c0}\\nc1: 1\\nskew: 2.0\\n"
        "# side 1 lognorm 3.0, E 2.0, alpha -1.0 (proj 0.0), 2 real roots\\n"
        "# side 1 MurphyE(Bf=1.000e+07,Bg=5.000e+06,area=1.000e+16)={me}\\n"
        "### Best MurphyE so far is {me}, av. exp_E 1.0, av. E 2.0\\n\\n"
    )
    body = "print('" + block.format(k=1, c0=22, me="5.0e-06") + block.format(
        k=0, c0=11, me="4.0e-06"
    ) + "')"
    _shim(bin_dir, "polyselect_ropt", body)

    runner = _runner(tmp_path)
    candidates = [_candidate("job-a", 11), _candidate("job-b", 22)]
    outcome = await runner.run_ropt(candidates, batch_id="batch", timeout_s=5)
    assert outcome.status is JobStatus.COMPLETED
    assert outcome.returncode == 0
    assert len(outcome.results) == 2
    by_job = {r.job_id: r for r in outcome.results}
    assert set(by_job) == {"job-a", "job-b"}
    assert by_job["job-a"].coeffs[0] == 11
    assert by_job["job-a"].murphy_e == pytest.approx(4.0e-06)
    assert by_job["job-b"].coeffs[0] == 22
    assert by_job["job-b"].murphy_e == pytest.approx(5.0e-06)
    assert all(r.stage == "root" for r in outcome.results)
    assert not (tmp_path / "work" / "batch").exists()


@pytest.mark.asyncio
async def test_ropt_empty_shortlist_is_a_noop(tmp_path: Path) -> None:
    """An empty candidate list completes immediately without spawning anything.

    Its cost is a measured zero, not an unknown: nothing ran, so charging the
    budget nothing is correct rather than merely unaccounted.
    """
    runner = _runner(tmp_path)  # no polyselect_ropt shim installed on purpose
    outcome = await runner.run_ropt([], batch_id="empty")
    assert outcome.status is JobStatus.COMPLETED
    assert outcome.results == []
    assert outcome.cpu_s == 0.0


# --- CPU accounting end to end (POSIX + GNU time) ----------------------------


@posix_only
@needs_gnu_time
@pytest.mark.asyncio
async def test_stage1_measures_cpu_seconds_not_wall_time(tmp_path: Path) -> None:
    """A busy child is charged the CPU it burned, and its scratch still vanishes.

    The shim spins for a fixed slice of CPU rather than sleeping, so a wrapper
    that silently reported wall time (or nothing at all) fails here.
    """
    _shim(
        tmp_path,
        "polyselect",
        "import time\n"
        "end = time.process_time() + 0.3\n"
        "while time.process_time() < end:\n"
        "    pass\n"
        "print('# Stat: total phase took 0.30s')",
    )

    runner = _runner(tmp_path)
    outcome = await runner.run_stage1(_job("cpu", timeout_s=30))
    assert outcome.status is JobStatus.COMPLETED
    assert outcome.cpu_s is not None
    assert outcome.cpu_s >= 0.2  # loose: the wrapper rounds to 10 ms ticks
    assert outcome.cado_cpu_s == pytest.approx(0.30)
    # The wrapper writes into scratch, so cleanup must still be total.
    assert not (tmp_path / "work" / "cpu").exists()


@posix_only
@needs_gnu_time
@pytest.mark.asyncio
async def test_wrapper_does_not_leak_into_captured_output(tmp_path: Path) -> None:
    """Timing goes to a file, never to stdout/stderr the parser reads."""
    _shim(
        tmp_path,
        "polyselect",
        "print('n: 1\\nY0: 1\\nY1: 1\\nc0: 1\\nc1: 1\\n"
        "# exp_E 14.45, lognorm 17.61, skew 610.22, 2 rroots\\n')",
    )

    runner = _runner(tmp_path)
    outcome = await runner.run_stage1(_job("clean", timeout_s=30))
    assert outcome.status is JobStatus.COMPLETED
    assert len(outcome.results) == 1
    assert "Command exited" not in (outcome.stderr or "")
    assert "elapsed" not in (outcome.stderr or "")


@posix_only
@needs_gnu_time
@pytest.mark.asyncio
async def test_timed_out_run_is_unaccounted_and_leaves_nothing_behind(
    tmp_path: Path,
) -> None:
    """A killed run reports no CPU, and the real child dies with the wrapper.

    The wrapper only writes its file after waiting on the child, so ``cpu_s`` is
    ``None`` by construction. The load-bearing part is the second assertion: the
    child is signalled through its process group, so a SIGKILL aimed at ``time``
    cannot orphan a ``polyselect`` that keeps burning the cores the timeout
    exists to reclaim.
    """
    marker = tmp_path / "still-alive"
    _shim(
        tmp_path,
        "polyselect",
        "import time\n"
        "time.sleep(3)\n"
        f"open({str(marker)!r}, 'w').close()\n"
        "time.sleep(60)",
    )

    runner = _runner(tmp_path)
    outcome = await runner.run_stage1(_job("killed", timeout_s=0.5))
    assert outcome.status is JobStatus.TIMEOUT
    assert outcome.cpu_s is None
    assert outcome.cado_cpu_s is None

    # Well past the shim's 3 s: an orphan would have touched the marker by now.
    await asyncio.sleep(4)
    assert not marker.exists()
