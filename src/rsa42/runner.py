"""Async execution layer for the two-stage polynomial-selection pipeline.

This module owns *only* process orchestration: building argv, spawning the
CADO-NFS binaries under :mod:`asyncio`, enforcing wall-clock timeouts, killing
runaway processes, and guaranteeing per-run scratch cleanup. It never inspects
the *meaning* of the output — that is :mod:`rsa42.parser`'s job. Strategies never
touch this module's internals; they hand it :class:`PolySelectJob` objects and
receive :class:`RunOutcome` objects.

Two entry points are exposed, one per pipeline stage:

* :meth:`PolyselectRunner.run_stage1` — size optimization (``polyselect``) over
  one leading-coefficient window. Returns every size-optimized candidate with
  its ``exp_E``.
* :meth:`PolyselectRunner.run_ropt` — root optimization (``polyselect_ropt``)
  over an arbitrary list of candidates: the *global* shortlist across all
  windows. This mirrors CADO-NFS's own driver, which keeps the best ``nrkeep``
  stage-1 candidates by ``exp_E`` before spending any root-sieve effort.
  Results are attributed back to the job that produced each candidate.

The two stages are deliberately *not* chained per job: root-optimizing each
window's own candidates spends the expensive stage on polynomials that would
never make the global shortlist. The driver (:mod:`rsa42.cli`) sweeps stage 1
over every window first, then calls :meth:`run_ropt` once on the shortlist.

Resilience contract (PLAN.md Phase 2 invariants):
    * Every stage runs under a timeout; on expiry the process tree is killed.
    * Scratch files are forced into a dedicated per-run dir under ``WORK_DIR``
      (never the system ``/tmp``) and are removed in a ``finally`` block so a
      crash/timeout/kill can never leak files.
    * A single failing job never propagates an exception that would crash the
      caller's main loop: failures are captured into :class:`RunOutcome`.

Stage-2 form (resolved in PLAN.md Phase 1 against build ``69ced0b19``): root
optimization is a standalone ``polyselect_ropt`` binary invoked as
``polyselect_ropt -inputpolys <file>``, where ``<file>`` holds one or more
polynomials in the ``.poly`` interchange format (``n:``, ``Y0:``, ``Y1:``,
``c0..cN:``). :data:`Stage2Mode` retains the ``FLAG``/``PYTHON`` alternatives so
a future CADO-NFS ref that changes the artifact only touches
:meth:`PolyselectRunner._stage2_argv`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import time
from enum import StrEnum
from pathlib import Path

from .config import Settings, get_settings
from .models import JobStatus, PolyResult, PolySelectJob, RunOutcome
from .parser import format_polys, parse_output

_log = logging.getLogger(__name__)


class Stage2Mode(StrEnum):
    """How stage-2 root optimization is invoked.

    The concrete value is determined by the Phase 1 build inspection; the runner
    branches on it in :meth:`PolyselectRunner._stage2_argv`.
    """

    STANDALONE = "standalone"  # separate `polyselect_ropt` binary
    FLAG = "flag"  # `polyselect --ropt` on the unified binary
    PYTHON = "python"  # `polyselect_ropt.py` wrapper


def _attribute_to_origin(
    results: list[PolyResult], candidates: list[PolyResult]
) -> list[PolyResult]:
    """Re-stamp root-optimized results with the job that produced their input.

    ``polyselect_ropt`` labels each output block ``### root-optimized polynomial
    K ###`` where ``K`` is the 0-based position of the input polynomial in the
    file it was given. The parser surfaces ``K`` as :attr:`PolyResult.index`, so
    each result can be traced back to the stage-1 job (and window) it came from.

    Args:
        results: Parsed stage-2 results, ``job_id`` still set to the batch id.
        candidates: The input polynomials, in the order they were written.

    Returns:
        The same results with ``job_id`` replaced by the originating job's id.
        When an index is missing or out of range and the batch came from more
        than one job, the result is attributed to the first candidate's job and
        a warning is logged (the polynomial and its score are still correct;
        only the provenance is uncertain).
    """
    origin_ids = {c.job_id for c in candidates}
    sole_origin = candidates[0].job_id if len(origin_ids) == 1 else None
    attributed: list[PolyResult] = []
    for result in results:
        if result.index is not None and 0 <= result.index < len(candidates):
            origin = candidates[result.index].job_id
        elif sole_origin is not None:
            origin = sole_origin
        else:
            origin = candidates[0].job_id
            _log.warning(
                "root-optimized polynomial without a usable input index (index=%s, "
                "%d candidates); attributing it to job %s. The CADO-NFS "
                "'### root-optimized polynomial K ###' header format may have changed.",
                result.index,
                len(candidates),
                origin,
            )
        attributed.append(result.model_copy(update={"job_id": origin}))
    return attributed


class PolyselectRunner:
    """Runs polyselect jobs through the two-stage pipeline asynchronously.

    Args:
        settings: Resolved :class:`~rsa42.config.Settings`. When omitted, a fresh
            instance is loaded from the environment.
        stage1_bin: Name of the stage-1 binary within ``cado_bin_dir``.
        stage2_mode: How stage-2 is invoked (see :class:`Stage2Mode`).
        stage2_bin: Name of the stage-2 binary/script (used for
            :attr:`Stage2Mode.STANDALONE` and :attr:`Stage2Mode.PYTHON`).
        stage2_extra_args: Additional raw ``flag -> value`` pairs appended to
            every stage-2 command line, e.g. ``{"-area": "3.2e10", "-Bf":
            "524288", "-Bg": "262144"}``. Murphy's E is defined relative to
            these sieving parameters, so they must match CADO-NFS's own
            ``polyselect_ropt`` invocation when comparing against it.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        stage1_bin: str = "polyselect",
        stage2_mode: Stage2Mode = Stage2Mode.STANDALONE,
        stage2_bin: str = "polyselect_ropt",
        stage2_extra_args: dict[str, str] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.stage1_bin = stage1_bin
        self.stage2_mode = stage2_mode
        self.stage2_bin = stage2_bin
        self.stage2_extra_args = dict(stage2_extra_args or {})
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
        binary = self.settings.resolved_bin_dir() / self.stage1_bin
        argv = [
            str(binary),
            "-n",
            job.n,
            "-degree",
            str(job.degree),
            # -P is a REQUIRED polyselect parameter (confirmed in Phase 1): the
            # degree-1 coeff of g(x) has two prime factors in [P, 2P]. A run
            # fails without it.
            "-P",
            str(job.p),
            "-admin",
            str(job.admin),
            "-admax",
            str(job.admax),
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

    def _stage2_argv(
        self,
        poly_file: Path,
        *,
        threads: int | None = None,
        ropteffort: float | None = None,
    ) -> list[str]:
        """Build the stage-2 (root optimization) command line.

        The exact form depends on :attr:`stage2_mode`, which is fixed by the
        Phase 1 build inspection. This is the single method expected to change
        if a future CADO-NFS build reshapes the stage-2 artifact.

        Args:
            poly_file: File holding the polynomial(s) to be root-optimized, in
                ``.poly`` interchange format (see :func:`rsa42.parser.format_polys`).
            threads: Optional worker-thread count (``-t``).
            ropteffort: Optional root-sieve effort (``-ropteffort``).

        Returns:
            The argv list for the stage-2 subprocess.
        """
        bin_dir = self.settings.resolved_bin_dir()
        if self.stage2_mode is Stage2Mode.FLAG:
            argv = [str(bin_dir / self.stage1_bin), "--ropt"]
        elif self.stage2_mode is Stage2Mode.PYTHON:
            argv = ["python3", str(bin_dir / self.stage2_bin)]
        else:  # STANDALONE
            argv = [str(bin_dir / self.stage2_bin)]
        if threads is not None:
            argv += ["-t", str(threads)]
        if ropteffort is not None:
            argv += ["-ropteffort", str(ropteffort)]
        for key, val in self.stage2_extra_args.items():
            argv += [key, val]
        argv += ["-inputpolys", str(poly_file)]
        return argv

    # --- subprocess plumbing ------------------------------------------------

    async def _run_subprocess(
        self,
        argv: list[str],
        scratch: Path,
        timeout_s: float,
    ) -> tuple[int | None, str, str, bool]:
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
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        except TimeoutError:
            proc.kill()
            # Reap the killed process so we don't leak a zombie / pending task.
            with contextlib.suppress(Exception):
                await proc.communicate()
            return None, "", "", True
        return (
            proc.returncode,
            stdout_b.decode("utf-8", errors="replace"),
            stderr_b.decode("utf-8", errors="replace"),
            False,
        )

    # --- public API ---------------------------------------------------------

    async def run_stage1(self, job: PolySelectJob) -> RunOutcome:
        """Run size optimization (``polyselect``) for one window.

        Never raises for operational failures: timeouts, non-zero exits, and
        unexpected exceptions are all folded into the returned
        :class:`RunOutcome`. Scratch space is always cleaned up.

        Args:
            job: The job (leading-coefficient window) to run.

        Returns:
            A :class:`RunOutcome` whose ``results`` are the size-optimized
            candidates (``stage == "size"``, scored by ``exp_e``; no Murphy's E
            yet).
        """
        timeout_s = job.timeout_s or self.settings.default_timeout_s
        scratch = self.settings.work_dir / job.job_id
        start = time.monotonic()
        try:
            scratch.mkdir(parents=True, exist_ok=True)
            argv = self._stage1_argv(job, scratch)
            rc, out, err, timed_out = await self._run_subprocess(argv, scratch, timeout_s)
            duration = time.monotonic() - start
            if timed_out:
                return RunOutcome(
                    job_id=job.job_id,
                    status=JobStatus.TIMEOUT,
                    duration_s=duration,
                    stdout=out,
                    stderr=err,
                    error=f"stage-1 timed out after {timeout_s}s",
                )
            if rc != 0:
                return RunOutcome(
                    job_id=job.job_id,
                    status=JobStatus.FAILED,
                    returncode=rc,
                    duration_s=duration,
                    stdout=out,
                    stderr=err,
                    error=f"stage-1 exited with code {rc}",
                )
            results = parse_output(out, job_id=job.job_id, stage="size")
            return RunOutcome(
                job_id=job.job_id,
                status=JobStatus.COMPLETED,
                returncode=rc,
                duration_s=duration,
                results=results,
                stdout=out,
                stderr=err,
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

    async def run_ropt(
        self,
        candidates: list[PolyResult],
        *,
        batch_id: str,
        threads: int | None = None,
        ropteffort: float | None = None,
        timeout_s: float | None = None,
    ) -> RunOutcome:
        """Run root optimization (``polyselect_ropt``) over a list of candidates.

        The candidates may come from many different stage-1 jobs (the global
        shortlist). They are written to a single ``.poly`` file in order, and
        every root-optimized result is attributed back to the job that produced
        its input polynomial via :func:`_attribute_to_origin`.

        Args:
            candidates: Size-optimized polynomials to root-optimize.
            batch_id: Unique id for this batch; also names the scratch subdir.
            threads: Optional worker-thread count (``-t``).
            ropteffort: Optional root-sieve effort (``-ropteffort``).
            timeout_s: Wall-clock timeout for the whole batch; falls back to the
                configured default when unset.

        Returns:
            A :class:`RunOutcome` whose ``job_id`` is ``batch_id`` and whose
            ``results`` (``stage == "root"``, carrying Murphy's E) are stamped
            with their originating job ids. An empty candidate list yields an
            immediate ``COMPLETED`` outcome with no results.
        """
        timeout = timeout_s or self.settings.default_timeout_s
        scratch = self.settings.work_dir / batch_id
        start = time.monotonic()
        if not candidates:
            return RunOutcome(job_id=batch_id, status=JobStatus.COMPLETED, duration_s=0.0)
        try:
            scratch.mkdir(parents=True, exist_ok=True)
            poly_file = scratch / "candidates.poly"
            poly_file.write_text(format_polys(candidates), encoding="utf-8")
            argv = self._stage2_argv(poly_file, threads=threads, ropteffort=ropteffort)
            rc, out, err, timed_out = await self._run_subprocess(argv, scratch, timeout)
            duration = time.monotonic() - start
            if timed_out:
                return RunOutcome(
                    job_id=batch_id,
                    status=JobStatus.TIMEOUT,
                    duration_s=duration,
                    stdout=out,
                    stderr=err,
                    error=f"stage-2 timed out after {timeout:.0f}s",
                )
            if rc != 0:
                return RunOutcome(
                    job_id=batch_id,
                    status=JobStatus.FAILED,
                    returncode=rc,
                    duration_s=duration,
                    stdout=out,
                    stderr=err,
                    error=f"stage-2 exited with code {rc}",
                )
            parsed = parse_output(out, job_id=batch_id, stage="root")
            return RunOutcome(
                job_id=batch_id,
                status=JobStatus.COMPLETED,
                returncode=rc,
                duration_s=duration,
                results=_attribute_to_origin(parsed, candidates),
                stdout=out,
                stderr=err,
            )
        except Exception as exc:  # noqa: BLE001 — main loop must never crash
            return RunOutcome(
                job_id=batch_id,
                status=JobStatus.FAILED,
                duration_s=time.monotonic() - start,
                error=f"{type(exc).__name__}: {exc}",
            )
        finally:
            shutil.rmtree(scratch, ignore_errors=True)


def _os_environ() -> dict[str, str]:
    """Return a copy of the current process environment.

    Wrapped in a helper so the import stays local and the runner's env handling
    is easy to stub in tests.
    """
    import os

    return dict(os.environ)
