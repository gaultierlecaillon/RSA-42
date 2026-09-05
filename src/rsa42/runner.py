"""Async execution layer for the two-stage polynomial-selection pipeline.

This module owns *only* process orchestration: building argv, spawning the
CADO-NFS binaries under :mod:`asyncio`, enforcing wall-clock timeouts, killing
runaway processes, and guaranteeing per-run scratch cleanup. It never inspects
the *meaning* of the output — that is :mod:`rsa42.parser`'s job. Strategies never
touch this module's internals; they hand it :class:`PolySelectJob` objects and
receive :class:`RunOutcome` objects.

Resilience contract (PLAN.md Phase 2 invariants):
    * Every stage runs under a timeout; on expiry the process tree is killed.
    * Scratch files are forced into a dedicated per-run dir under ``WORK_DIR``
      (never the system ``/tmp``) and are removed in a ``finally`` block so a
      crash/timeout/kill can never leak files.
    * A single failing job never propagates an exception that would crash the
      caller's main loop: failures are captured into :class:`RunOutcome`.

Stage-2 form (resolved in PLAN.md Phase 1 against the pinned build
``69ced0b19``): root optimization is a standalone ``polyselect_ropt`` binary
invoked as ``polyselect_ropt -inputpolys <file>``, where ``<file>`` is the raw
stage-1 stdout (verified to be accepted directly). :data:`Stage2Mode` retains
the ``FLAG``/``PYTHON`` alternatives so a future CADO-NFS ref that changes the
artifact only touches :meth:`PolyselectRunner._stage2_argv`.
"""

from __future__ import annotations

import asyncio
import shutil
import time
from enum import Enum
from pathlib import Path
from typing import Optional

from .config import Settings, get_settings
from .models import JobStatus, PolyResult, PolySelectJob, RunOutcome
from .parser import parse_output


class Stage2Mode(str, Enum):
    """How stage-2 root optimization is invoked.

    The concrete value is determined by the Phase 1 build inspection; the runner
    branches on it in :meth:`PolyselectRunner._stage2_argv`.
    """

    STANDALONE = "standalone"  # separate `polyselect_ropt` binary
    FLAG = "flag"  # `polyselect --ropt` on the unified binary
    PYTHON = "python"  # `polyselect_ropt.py` wrapper


class PolyselectRunner:
    """Runs polyselect jobs through the two-stage pipeline asynchronously.

    Args:
        settings: Resolved :class:`~rsa42.config.Settings`. When omitted, a fresh
            instance is loaded from the environment.
        stage1_bin: Name of the stage-1 binary within ``cado_bin_dir``.
        stage2_mode: How stage-2 is invoked (see :class:`Stage2Mode`).
        stage2_bin: Name of the stage-2 binary/script (used for
            :attr:`Stage2Mode.STANDALONE` and :attr:`Stage2Mode.PYTHON`).
    """

    def __init__(
        self,
        settings: Optional[Settings] = None,
        *,
        stage1_bin: str = "polyselect",
        stage2_mode: Stage2Mode = Stage2Mode.STANDALONE,
        stage2_bin: str = "polyselect_ropt",
    ) -> None:
        self.settings = settings or get_settings()
        self.stage1_bin = stage1_bin
        self.stage2_mode = stage2_mode
        self.stage2_bin = stage2_bin
        self.settings.ensure_dirs()

    # --- argv construction --------------------------------------------------

    def _stage1_argv(self, job: PolySelectJob, scratch: Path) -> list[str]:
        """Build the stage-1 (size optimization) command line.

        Args:
            job: The job to run.
            scratch: Per-run scratch directory (forced as the temp location).

        Returns:
            The argv list for the stage-1 subprocess.
        """
        binary = self.settings.cado_bin_dir / self.stage1_bin
        argv = [
            str(binary),
            "-n", job.n,
            "-degree", str(job.degree),
            # -P is a REQUIRED polyselect parameter (confirmed in Phase 1): the
            # degree-1 coeff of g(x) has two prime factors in [P, 2P]. A run
            # fails without it.
            "-P", str(job.p),
            "-admin", str(job.admin),
            "-admax", str(job.admax),
        ]
        if job.incr is not None:
            argv += ["-incr", str(job.incr)]
        if job.nq is not None:
            argv += ["-nq", str(job.nq)]
        if job.threads is not None:
            argv += ["-t", str(job.threads)]
        # Intermediate files are forced into the per-run scratch dir via the
        # child's TMPDIR (see _run_subprocess), never the system /tmp.
        for key, val in job.extra_args.items():
            argv += [key, val]
        return argv

    def _stage2_argv(self, job: PolySelectJob, poly_file: Path, scratch: Path) -> list[str]:
        """Build the stage-2 (root optimization) command line.

        The exact form depends on :attr:`stage2_mode`, which is fixed by the
        Phase 1 build inspection. This is the single method expected to change
        once the real stage-2 artifact is classified.

        Args:
            job: The job being processed.
            poly_file: File holding the stage-1 polynomial to be root-optimized.
            scratch: Per-run scratch directory.

        Returns:
            The argv list for the stage-2 subprocess.
        """
        if self.stage2_mode is Stage2Mode.FLAG:
            argv = [str(self.settings.cado_bin_dir / self.stage1_bin), "--ropt"]
        elif self.stage2_mode is Stage2Mode.PYTHON:
            argv = ["python3", str(self.settings.cado_bin_dir / self.stage2_bin)]
        else:  # STANDALONE
            argv = [str(self.settings.cado_bin_dir / self.stage2_bin)]
        argv += ["-inputpolys", str(poly_file)]
        if job.threads is not None:
            argv += ["-t", str(job.threads)]
        if job.ropteffort is not None:
            argv += ["-ropteffort", str(job.ropteffort)]
        return argv

    # --- subprocess plumbing ------------------------------------------------

    async def _run_subprocess(
        self,
        argv: list[str],
        scratch: Path,
        timeout_s: float,
    ) -> tuple[Optional[int], str, str, bool]:
        """Spawn a subprocess, capture output, enforce timeout, kill on expiry.

        Args:
            argv: Command line to execute.
            scratch: Working directory; also exported as ``TMPDIR`` so the child
                writes its intermediate files there rather than the system tmp.
            timeout_s: Wall-clock timeout in seconds.

        Returns:
            Tuple ``(returncode, stdout, stderr, timed_out)``. ``returncode`` is
            ``None`` when the process was killed due to timeout.
        """
        env = {"TMPDIR": str(scratch), "TMP": str(scratch), "TEMP": str(scratch)}
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(scratch),
            env={**_os_environ(), **env},
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=timeout_s
            )
        except asyncio.TimeoutError:
            proc.kill()
            # Reap the killed process so we don't leak a zombie / pending task.
            try:
                await proc.communicate()
            except Exception:
                pass
            return None, "", "", True
        return (
            proc.returncode,
            stdout_b.decode("utf-8", errors="replace"),
            stderr_b.decode("utf-8", errors="replace"),
            False,
        )

    # --- public API ---------------------------------------------------------

    async def run_job(self, job: PolySelectJob) -> RunOutcome:
        """Execute one job through both stages, returning a terminal outcome.

        Never raises for operational failures: timeouts, non-zero exits, and
        unexpected exceptions are all folded into the returned
        :class:`RunOutcome`. Scratch space is always cleaned up.

        Args:
            job: The job to run.

        Returns:
            A :class:`RunOutcome` describing the terminal state and any parsed
            polynomials.
        """
        timeout_s = job.timeout_s or self.settings.default_timeout_s
        scratch = self.settings.work_dir / job.job_id
        start = time.monotonic()
        try:
            scratch.mkdir(parents=True, exist_ok=True)

            # --- Stage 1: size optimization ---
            argv1 = self._stage1_argv(job, scratch)
            rc1, out1, err1, timed_out = await self._run_subprocess(
                argv1, scratch, timeout_s
            )
            duration = time.monotonic() - start
            if timed_out:
                return RunOutcome(
                    job_id=job.job_id,
                    status=JobStatus.TIMEOUT,
                    duration_s=duration,
                    stdout=out1,
                    stderr=err1,
                    error=f"stage-1 timed out after {timeout_s}s",
                )
            if rc1 != 0:
                return RunOutcome(
                    job_id=job.job_id,
                    status=JobStatus.FAILED,
                    returncode=rc1,
                    duration_s=duration,
                    stdout=out1,
                    stderr=err1,
                    error=f"stage-1 exited with code {rc1}",
                )

            stage1_results = parse_output(out1, job_id=job.job_id, stage="size")

            # --- Stage 2: root optimization ---
            # Persist stage-1 output for stage-2 to consume.
            poly_file = scratch / "stage1.poly"
            poly_file.write_text(out1, encoding="utf-8")
            argv2 = self._stage2_argv(job, poly_file, scratch)
            remaining = max(1.0, timeout_s - (time.monotonic() - start))
            rc2, out2, err2, timed_out2 = await self._run_subprocess(
                argv2, scratch, remaining
            )
            duration = time.monotonic() - start
            if timed_out2:
                return RunOutcome(
                    job_id=job.job_id,
                    status=JobStatus.TIMEOUT,
                    duration_s=duration,
                    results=stage1_results,
                    stdout=out2,
                    stderr=err2,
                    error=f"stage-2 timed out after {remaining:.0f}s",
                )
            if rc2 != 0:
                return RunOutcome(
                    job_id=job.job_id,
                    status=JobStatus.FAILED,
                    returncode=rc2,
                    duration_s=duration,
                    results=stage1_results,
                    stdout=out2,
                    stderr=err2,
                    error=f"stage-2 exited with code {rc2}",
                )

            stage2_results = parse_output(out2, job_id=job.job_id, stage="root")
            results = stage2_results or stage1_results
            return RunOutcome(
                job_id=job.job_id,
                status=JobStatus.COMPLETED,
                returncode=rc2,
                duration_s=duration,
                results=results,
                stdout=out2,
                stderr=err2,
            )
        except Exception as exc:  # noqa: BLE001 — main loop must never crash
            return RunOutcome(
                job_id=job.job_id,
                status=JobStatus.FAILED,
                duration_s=time.monotonic() - start,
                error=f"{type(exc).__name__}: {exc}",
            )
        finally:
            # Guaranteed cleanup: a crash/timeout/kill can never leak scratch.
            shutil.rmtree(scratch, ignore_errors=True)


def _os_environ() -> dict[str, str]:
    """Return a copy of the current process environment.

    Wrapped in a helper so the import stays local and the runner's env handling
    is easy to stub in tests.
    """
    import os

    return dict(os.environ)
