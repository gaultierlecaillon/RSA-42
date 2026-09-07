"""Unit tests for the async execution layer :mod:`rsa42.runner`.

The runner's contract is that a single job never crashes the loop: timeouts and
non-zero exits are folded into a terminal :class:`RunOutcome`, and per-run
scratch is always cleaned up.

Two kinds of coverage:

* **argv construction** — pure, runs on every platform.
* **real subprocess orchestration** — spawn/timeout/kill/cleanup, exercised
  against tiny POSIX shims. The harness is Linux/WSL-only (per PLAN.md), so
  these are skipped on non-POSIX platforms.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from rsa42.config import Settings
from rsa42.models import JobStatus, PolySelectJob
from rsa42.runner import PolyselectRunner, Stage2Mode

POSIX = sys.platform != "win32"
pytestmark = pytest.mark.skipif(
    not POSIX, reason="subprocess shims require POSIX shebang execution"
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
    argv = runner._stage2_argv(_job(), tmp_path / "in.poly", tmp_path)
    assert argv[0].endswith("polyselect_ropt")
    assert argv[-2:] == ["-inputpolys", str(tmp_path / "in.poly")]


def test_stage2_flag_and_python_forms(tmp_path: Path) -> None:
    runner = _runner(tmp_path)
    for mode, first in [
        (Stage2Mode.FLAG, "polyselect"),  # unified binary with --ropt
        (Stage2Mode.PYTHON, "python3"),  # interpreter + python wrapper
    ]:
        runner.stage2_mode = mode
        runner.stage2_bin = "polyselect_ropt.py"
        argv = runner._stage2_argv(_job(), tmp_path / "in.poly", tmp_path)
        assert first in argv[0]
        assert "--ropt" in argv if mode is Stage2Mode.FLAG else True
        assert argv[-2:] == ["-inputpolys", str(tmp_path / "in.poly")]


# --- real subprocess orchestration (POSIX only) ------------------------------


@pytest.mark.asyncio
async def test_timeout_kills_process_and_cleans_scratch(tmp_path: Path) -> None:
    """A stage that outlives its timeout is killed and scratch is removed."""
    bin_dir = tmp_path
    _shim(bin_dir, "polyselect", "import time; time.sleep(60)")

    runner = _runner(tmp_path)
    outcome = await runner.run_job(_job("long", timeout_s=0.5))
    assert outcome.status is JobStatus.TIMEOUT
    assert outcome.returncode is None
    assert "timed out" in (outcome.error or "")
    assert not (tmp_path / "work" / "long").exists()
    assert (tmp_path / "work").exists()


@pytest.mark.asyncio
async def test_stage2_failure_folded_and_scratch_cleaned(tmp_path: Path) -> None:
    """A failing stage-2 is a FAILED outcome, never an exception."""
    bin_dir = tmp_path
    _shim(bin_dir, "polyselect", "print('n: 1\\nY0: 1\\nY1: 1\\nc0: 1\\nc1: 1\\n')")
    _shim(bin_dir, "polyselect_ropt", "import sys; sys.exit(3)")

    runner = _runner(tmp_path)
    outcome = await runner.run_job(_job("s2", timeout_s=5))
    assert outcome.status is JobStatus.FAILED
    assert outcome.returncode == 3
    assert "stage-2 exited with code 3" in (outcome.error or "")
    assert not (tmp_path / "work" / "s2").exists()


@pytest.mark.asyncio
async def test_success_parses_stage2_results(tmp_path: Path) -> None:
    """A clean two-stage run produces completed results from stage-2 output."""
    bin_dir = tmp_path
    _shim(bin_dir, "polyselect", "print('n: 1\\nY0: 1\\nY1: 1\\nc0: 1\\nc1: 1\\n')")
    _shim(
        bin_dir,
        "polyselect_ropt",
        "print('n: 1\\nY0: 1\\nY1: 1\\nc0: 1\\nc1: 1\\nskew: 2.0\\n"
        "# side 1 lognorm 3.0, E 2.0, alpha -1.0 (proj 0.0), 2 real roots\\n"
        "# side 1 MurphyE(Bf=1.000e+07,Bg=5.000e+06,area=1.000e+16)=5.0e-06\\n')",
    )

    runner = _runner(tmp_path)
    outcome = await runner.run_job(_job("ok", timeout_s=5))
    assert outcome.status is JobStatus.COMPLETED
    assert outcome.returncode == 0
    assert len(outcome.results) == 1
    assert outcome.results[0].murphy_e == pytest.approx(5.0e-06)
    assert outcome.results[0].stage == "root"
    assert not (tmp_path / "work" / "ok").exists()
