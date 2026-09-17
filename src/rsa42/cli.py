"""Command-line entry point: the driver that wires the harness together.

The CLI is the only component that knows about all the others. It owns the
control flow the design keeps out of the individual layers:

    stage 1 (sweep):  strategy.propose() -> runner.run_stage1() -> storage.save_outcome()
                                                                 -> strategy.observe()
    stage 2 (once):   shortlist_by_exp_e(all stage-1 results) -> runner.run_ropt()
                                                                 -> storage.save_results()

Strategies never spawn processes or touch the database; the runner never selects
coefficient windows; storage never executes anything. This module composes them.

Root optimization is *global*: every window is size-optimized first, then only
the best ``--nrkeep`` candidates across the whole run, ranked by ``exp_E``, are
root-optimized. This is the same shape as CADO-NFS's own ``cado-nfs.py`` driver
(``polyselect1`` -> ``nrkeep`` -> ``polyselect2``) and avoids spending root-sieve
effort on candidates that would never make the shortlist.

Three subcommands are provided:

    * ``run``   -- drive a strategy through the runner for a bounded job budget,
      persisting every outcome and reporting the best Murphy's E found.
    * ``best``  -- query the database for the globally best polynomials so far.
    * ``suite`` -- generate or verify the benchmark numbers every measurement is
      reported against (see :mod:`rsa42.suites`).

Concurrency is bounded by ``--concurrency``: stage-1 jobs are pumped from the
(possibly unbounded) strategy into an :mod:`asyncio` worker pool so at most N run
at once, and the shortlist is root-optimized in at most N parallel batches.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid
from collections.abc import Iterator
from pathlib import Path

from .config import ConfigError, Settings, get_settings
from .models import JobStatus, PolyResult, PolySelectJob, RunOutcome
from .parser import shortlist_by_exp_e
from .runner import PolyselectRunner, Stage2Mode
from .storage import Storage
from .strategies import STRATEGIES, Strategy
from .suites import generate_suite, load_suite, save_suite, verify_suite


def _build_strategy(args: argparse.Namespace) -> Strategy:
    """Instantiate the requested strategy from parsed CLI arguments.

    Args:
        args: Parsed arguments from the ``run`` subcommand.

    Returns:
        A ready-to-use :class:`~rsa42.strategies.base.Strategy`.

    Raises:
        SystemExit: If the named strategy is unknown.
    """
    strategy_cls = STRATEGIES.get(args.strategy)
    if strategy_cls is None:
        known = ", ".join(sorted(STRATEGIES))
        raise SystemExit(f"unknown strategy {args.strategy!r}; choose from: {known}")

    kwargs: dict[str, object] = {
        "p": args.p,
        "admin": args.admin,
        "admax": args.admax,
        "window": args.window,
        "threads": args.threads,
        "incr": args.incr,
        "nq": args.nq,
    }
    # The random strategy accepts an optional seed for reproducibility.
    if args.strategy == "random":
        kwargs["seed"] = args.seed
    return strategy_cls(args.n, args.degree, **kwargs)  # type: ignore[arg-type]


async def _drive(
    strategy: Strategy,
    runner: PolyselectRunner,
    storage: Storage,
    *,
    budget: int,
    concurrency: int,
) -> list[RunOutcome]:
    """Pump up to ``budget`` stage-1 jobs through the runner at ``concurrency`` width.

    The strategy's (possibly unbounded) proposal stream is consumed lazily so
    that unbounded strategies (e.g. random) terminate once the budget is spent.
    Each finished job is persisted and fed back to the strategy via
    :meth:`Strategy.observe`.

    Args:
        strategy: Source of jobs and sink for observations.
        runner: Execution layer.
        storage: Persistence layer.
        budget: Maximum number of jobs to execute.
        concurrency: Maximum number of jobs running simultaneously.

    Returns:
        The list of terminal :class:`RunOutcome` objects, in completion order.
    """
    proposals: Iterator[PolySelectJob] = strategy.propose()
    queue: asyncio.Queue[PolySelectJob | None] = asyncio.Queue()
    slots = asyncio.Semaphore(concurrency)
    outcomes: list[RunOutcome] = []
    launched = 0

    async def _worker() -> None:
        """Run one job at a time; exits when it sees the ``None`` sentinel."""
        while True:
            item = await queue.get()
            if item is None:
                queue.task_done()
                return
            try:
                outcome = await runner.run_stage1(item)
            except Exception as exc:  # noqa: BLE001 — worker loop must survive
                outcome = RunOutcome(
                    job_id=item.job_id,
                    status=JobStatus.FAILED,
                    error=f"{type(exc).__name__}: {exc}",
                )
            storage.save_outcome(outcome)
            strategy.observe(outcome)
            outcomes.append(outcome)
            _report_outcome(outcome)
            queue.task_done()
            slots.release()

    async def _producer() -> None:
        """Feed the queue from the strategy at most ``budget`` times total.

        A slot is acquired *before* the next proposal is pulled, so at most
        ``concurrency`` jobs are outstanding at once and unbounded strategies
        are pulled lazily. Because a worker releases its slot only after calling
        :meth:`Strategy.observe`, every proposal after the initial burst happens
        *after* at least one completed outcome has been observed — adaptive
        strategies can steer the remaining budget.
        """
        nonlocal launched
        while launched < budget:
            await slots.acquire()
            try:
                job = next(proposals)
            except StopIteration:
                slots.release()
                return
            storage.save_job(job, status=JobStatus.RUNNING)
            await queue.put(job)
            launched += 1

    workers = [asyncio.create_task(_worker()) for _ in range(concurrency)]
    await _producer()
    # Drain the in-flight jobs, then stop every worker via a sentinel each.
    await queue.join()
    for _ in workers:
        await queue.put(None)
    await asyncio.gather(*workers)

    return outcomes


async def _ropt_shortlist(
    runner: PolyselectRunner,
    storage: Storage,
    candidates: list[PolyResult],
    *,
    concurrency: int,
    threads: int | None,
    ropteffort: float | None,
) -> list[RunOutcome]:
    """Root-optimize a shortlist, spread over at most ``concurrency`` batches.

    Candidates are dealt round-robin (best-first) so every batch holds a mix of
    ranks: a single timed-out batch cannot take the entire top of the shortlist
    with it. Each batch's results are persisted as soon as it finishes.

    Args:
        runner: Execution layer.
        storage: Persistence layer.
        candidates: Shortlisted stage-1 results, best first.
        concurrency: Maximum number of simultaneous ``polyselect_ropt`` runs.
        threads: Optional per-batch thread count.
        ropteffort: Optional root-sieve effort.

    Returns:
        One :class:`RunOutcome` per batch, in completion order.
    """
    if not candidates:
        return []
    nbatches = max(1, min(concurrency, len(candidates)))
    batches = [candidates[i::nbatches] for i in range(nbatches)]
    outcomes: list[RunOutcome] = []

    async def _one(batch: list[PolyResult]) -> None:
        outcome = await runner.run_ropt(
            batch,
            batch_id=f"ropt-{uuid.uuid4().hex[:12]}",
            threads=threads,
            ropteffort=ropteffort,
        )
        storage.save_results(outcome.results)
        outcomes.append(outcome)
        _report_ropt(outcome, len(batch))

    await asyncio.gather(*(_one(batch) for batch in batches))
    return outcomes


async def _run_pipeline(
    strategy: Strategy,
    runner: PolyselectRunner,
    storage: Storage,
    *,
    budget: int,
    concurrency: int,
    nrkeep: int = 32,
    nrkeep_ratio: float | None = None,
    threads: int | None = None,
    ropteffort: float | None = None,
) -> tuple[list[RunOutcome], list[RunOutcome]]:
    """Run the full search: stage-1 sweep, then shortlist and root-optimize.

    Args:
        strategy: Source of jobs and sink for observations.
        runner: Execution layer.
        storage: Persistence layer.
        budget: Maximum number of stage-1 jobs.
        concurrency: Maximum simultaneous subprocesses in either phase.
        nrkeep: Size of the global shortlist by ``exp_E`` (``<= 0``
            root-optimizes every candidate). Ignored if ``nrkeep_ratio`` is set.
        nrkeep_ratio: If set (0 < ratio <= 1), keeps the top ``ratio`` fraction
            of stage-1 candidates by ``exp_E`` for root optimization, overriding
            ``nrkeep``. Defaults to ``None``, in which case ``nrkeep`` is used.
        threads: Optional thread count for the ropt batches.
        ropteffort: Optional root-sieve effort for the ropt batches.

    Returns:
        ``(job_outcomes, ropt_outcomes)``: the stage-1 outcomes (one per job,
        carrying size-optimized candidates) and the root-optimization outcomes
        (one per batch, carrying Murphy's E).
    """
    job_outcomes = await _drive(
        strategy,
        runner,
        storage,
        budget=budget,
        concurrency=concurrency,
    )

    all_size = [r for o in job_outcomes for r in o.results if r.stage == "size"]
    total_candidates = len(all_size)

    # Apply ratio if provided; otherwise use absolute count
    if nrkeep_ratio is not None and nrkeep_ratio > 0 and nrkeep_ratio <= 1:
        effective_keep = max(1, int(total_candidates * nrkeep_ratio))
        print(
            f"\nStage 1 done: {total_candidates} size-optimized polynomials; "
            f"root-optimizing top {effective_keep} ({nrkeep_ratio*100:.1f}%) by exp_E "
            f"(ratio mode, nrkeep={nrkeep} ignored)."
        )
        candidates = shortlist_by_exp_e(all_size, effective_keep, total_candidates)
    else:
        print(
            f"\nStage 1 done: {total_candidates} size-optimized polynomials; "
            f"root-optimizing the best {nrkeep} by exp_E."
        )
        candidates = shortlist_by_exp_e(all_size, nrkeep, total_candidates)

    ropt_outcomes = await _ropt_shortlist(
        runner,
        storage,
        candidates,
        concurrency=concurrency,
        threads=threads,
        ropteffort=ropteffort,
    )
    return job_outcomes, ropt_outcomes


def _format_cost(outcome: RunOutcome) -> str:
    """Render an outcome's cost as ``"12.3s / 95.1 core-s"``.

    Wall clock comes first because it is what the operator is waiting on, but
    core-seconds are the figure every budget in ``doc/workplan.md`` is stated in,
    and on a ``-t 16`` run the two differ by an order of magnitude. Falls back to
    CADO's self-reported CPU when no GNU ``time`` wrapper was available, and to
    wall clock alone when neither is. The two sources are deliberately *not*
    distinguished here — this is a progress line; the database keeps them apart.

    Args:
        outcome: The outcome to summarize.

    Returns:
        A compact cost string, with ``"?"`` standing in for an unknown duration.
    """
    wall = f"{outcome.duration_s:.1f}s" if outcome.duration_s is not None else "?"
    cpu = outcome.cpu_s if outcome.cpu_s is not None else outcome.cado_cpu_s
    return f"{wall} / {cpu:.1f} core-s" if cpu is not None else wall


def _total_cpu_s(outcomes: list[RunOutcome]) -> tuple[float, int]:
    """Total the measured CPU seconds over a list of outcomes.

    This is the per-run version of the budget accounting the whole plan rests on
    (``doc/workplan.md`` P0-1), and the number that fills the P0-3 cost table.
    Runs the wrapper could not account for are *counted*, not silently treated as
    zero, so a partially measured total can never be mistaken for a cheap one.

    Args:
        outcomes: Outcomes from one stage.

    Returns:
        Tuple ``(core_seconds, unaccounted_runs)``.
    """
    total = 0.0
    missing = 0
    for outcome in outcomes:
        cpu = outcome.cpu_s if outcome.cpu_s is not None else outcome.cado_cpu_s
        if cpu is None:
            missing += 1
        else:
            total += cpu
    return total, missing


def _report_outcome(outcome: RunOutcome) -> None:
    """Print a one-line summary of a completed stage-1 job."""
    size_scored = [r.exp_e for r in outcome.results if r.exp_e is not None]
    if size_scored:
        detail = f"{len(size_scored)} size-opt polys, best exp_E={min(size_scored):.2f}"
    elif outcome.error:
        detail = outcome.error
    else:
        detail = "no polynomial parsed"
    print(f"[{outcome.status.value:>9}] {outcome.job_id[:8]} ({_format_cost(outcome)})  {detail}")


def _report_ropt(outcome: RunOutcome, n_inputs: int) -> None:
    """Print a one-line summary of a root-optimization batch."""
    best = outcome.best
    if best is not None and best.murphy_e is not None:
        detail = f"{n_inputs} in -> {len(outcome.results)} out, best MurphyE={best.murphy_e:.3e}"
    elif outcome.error:
        detail = outcome.error
    else:
        detail = f"{n_inputs} in -> no polynomial parsed"
    print(f"[{outcome.status.value:>9}] {outcome.job_id[:13]} ({_format_cost(outcome)})  {detail}")


def _required_binaries(stage2_mode: Stage2Mode) -> tuple[str, ...]:
    """Return the CADO-NFS binaries that must exist for a given stage-2 mode.

    Stage 1 always needs ``polyselect``. Stage 2 needs a separate
    ``polyselect_ropt`` binary only in :attr:`Stage2Mode.STANDALONE`; the
    :attr:`Stage2Mode.FLAG` form re-invokes ``polyselect`` and the
    :attr:`Stage2Mode.PYTHON` form shells out to an interpreter, so neither adds
    a binary the preflight can meaningfully check for here.

    Args:
        stage2_mode: How stage-2 root optimization is invoked.

    Returns:
        The basenames that :meth:`Settings.preflight` must find in
        ``cado_bin_dir``.
    """
    if stage2_mode is Stage2Mode.STANDALONE:
        return ("polyselect", "polyselect_ropt")
    return ("polyselect",)


def _stage2_extra_args(args: argparse.Namespace) -> dict[str, str]:
    """Collect the optional Murphy's E sieving parameters for stage 2.

    ``polyselect_ropt`` scores each candidate by Murphy's E over a sieving
    ``-area`` with smoothness bounds ``-Bf`` / ``-Bg``. CADO-NFS derives these
    from its per-size sieving parameters (``I``, ``lim0``, ``lim1``); when the
    flags are omitted the binary's defaults apply, and the resulting Murphy's E
    is on a different scale from CADO-NFS's own runs.

    Args:
        args: Parsed arguments from the ``run`` subcommand.

    Returns:
        Raw ``flag -> value`` pairs for :class:`PolyselectRunner`.
    """
    extra: dict[str, str] = {}
    if args.area is not None:
        extra["-area"] = repr(args.area)
    if args.bf is not None:
        extra["-Bf"] = repr(args.bf)
    if args.bg is not None:
        extra["-Bg"] = repr(args.bg)
    return extra


def _cmd_run(args: argparse.Namespace) -> int:
    """Handle the ``run`` subcommand.

    Args:
        args: Parsed CLI arguments.

    Returns:
        Process exit code (0 on success).
    """
    settings: Settings = get_settings()
    stage2_mode = Stage2Mode(args.stage2_mode)

    # Fail fast on a misconfigured environment: a single, actionable message up
    # front beats every job failing opaquely with a subprocess FileNotFoundError.
    try:
        settings.preflight(stage_binaries=_required_binaries(stage2_mode))
    except ConfigError as exc:
        print(f"error: {exc}")
        return 2

    settings.ensure_dirs()

    strategy = _build_strategy(args)
    runner = PolyselectRunner(
        settings, stage2_mode=stage2_mode, stage2_extra_args=_stage2_extra_args(args)
    )
    storage = Storage(settings)

    # Determine effective nrkeep: ratio takes precedence over count
    if args.nrkeep_ratio is not None and args.nrkeep_ratio > 0:
        pass  # ratio mode; effective nrkeep computed in _run_pipeline

    job_outcomes, ropt_outcomes = asyncio.run(
        _run_pipeline(
            strategy,
            runner,
            storage,
            budget=args.budget,
            concurrency=args.concurrency,
            nrkeep=args.nrkeep,
            threads=args.threads,
            ropteffort=args.ropteffort,
            # Pass nrkeep_ratio so the pipeline can apply it after knowing total candidates
            nrkeep_ratio=args.nrkeep_ratio,
        )
    )

    completed = sum(1 for o in job_outcomes if o.status is JobStatus.COMPLETED)
    scored = [r for o in ropt_outcomes for r in o.results if r.murphy_e is not None]
    print(
        f"\nDone: {completed}/{len(job_outcomes)} jobs completed, "
        f"{len(scored)} root-optimized polynomials scored."
    )
    stage1_cpu, stage1_missing = _total_cpu_s(job_outcomes)
    stage2_cpu, stage2_missing = _total_cpu_s(ropt_outcomes)
    unaccounted = stage1_missing + stage2_missing
    note = f"  [{unaccounted} run(s) unaccounted]" if unaccounted else ""
    print(
        f"Selection cost: stage 1 {stage1_cpu:.1f} core-s, "
        f"stage 2 {stage2_cpu:.1f} core-s, "
        f"total {stage1_cpu + stage2_cpu:.1f} core-s{note}"
    )
    best = max(scored, key=lambda r: r.murphy_e or 0.0, default=None)
    if best is not None:
        print(f"Best MurphyE this run: {best.murphy_e:.6e} (job {best.job_id[:8]})")
    return 0


def _cmd_best(args: argparse.Namespace) -> int:
    """Handle the ``best`` subcommand.

    Args:
        args: Parsed CLI arguments.

    Returns:
        Process exit code (0 on success).
    """
    storage = Storage(get_settings())
    rows = storage.best_results(limit=args.limit)
    if not rows:
        print("No scored polynomials in the database yet.")
        return 0
    print(f"Top {len(rows)} polynomials by Murphy's E:")
    for rank, r in enumerate(rows, start=1):
        me = f"{r.murphy_e:.6e}" if r.murphy_e is not None else "n/a"
        alpha = f"{r.alpha:.3f}" if r.alpha is not None else "n/a"
        print(
            f"  {rank:>2}. MurphyE={me}  alpha={alpha}  stage={r.stage or '?'}  job={r.job_id[:8]}"
        )
    return 0


def _cmd_suite(args: argparse.Namespace) -> int:
    """Handle the ``suite`` subcommand: generate or verify a benchmark suite.

    Args:
        args: Parsed CLI arguments.

    Returns:
        Process exit code; 1 if verification found a problem.
    """
    out = Path(args.out)

    if args.verify:
        if not out.exists():
            print(f"error: {out} does not exist")
            return 1
        suite = load_suite(out)
        problems = verify_suite(suite)
        for problem in problems:
            print(f"FAIL {problem}")
        if problems:
            print(f"{len(problems)} problem(s) in {out}")
            return 1
        print(
            f"OK: {len(suite.numbers)} numbers in '{suite.name}' reproduce from their "
            f"seeds, and every factor pair is prime ({suite.generator})."
        )
        return 0

    suite = generate_suite(args.name, args.digits, args.count, args.seed)

    # Overwriting a committed suite with different numbers would invalidate
    # every measurement that cites a number id, and would do it silently. Only
    # a byte-identical regeneration is allowed to proceed unasked.
    if out.exists():
        existing = load_suite(out)
        if existing.model_dump() != suite.model_dump():
            print(f"error: {out} already exists and holds different numbers.")
            print(
                f"  Existing: '{existing.name}' via seed '{existing.master_seed}' "
                f"({len(existing.numbers)} numbers, {existing.generator})"
            )
            print(
                "  Refusing to overwrite: results already reported against those ids "
                "would no longer be reproducible."
            )
            if not args.force:
                print("  Pass --force if you really mean to replace the suite.")
                return 1

    save_suite(suite, out)
    by_size: dict[int, list[str]] = {}
    for entry in suite.numbers:
        by_size.setdefault(entry.digits, []).append(entry.id)
    print(f"Wrote {len(suite.numbers)} numbers to {out} (generator {suite.generator})")
    for digits, ids in sorted(by_size.items()):
        print(f"  c{digits}: {', '.join(ids)}")
    print(f"Reproduce with: rsa42 suite --verify --out {out}")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    """Construct the top-level argument parser with subcommands."""
    parser = argparse.ArgumentParser(
        prog="rsa42",
        description=(
            "Async harness orchestrating CADO-NFS polynomial selection for GNFS on RSA-sized N."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # --- run ---
    run = sub.add_parser("run", help="drive a strategy through the pipeline")
    run.add_argument("-n", required=True, help="integer to factor (decimal string)")
    run.add_argument("--degree", "-d", type=int, required=True, help="polynomial degree")
    run.add_argument(
        "-P",
        "--p",
        dest="p",
        type=int,
        required=True,
        help="prime bound -P for g(x)'s degree-1 coeff (required by polyselect)",
    )
    run.add_argument("--admin", type=int, required=True, help="leading-coeff lower bound")
    run.add_argument("--admax", type=int, required=True, help="leading-coeff upper bound")
    run.add_argument("--window", type=int, required=True, help="per-job coeff window width")
    run.add_argument(
        "--strategy",
        choices=sorted(STRATEGIES),
        default="grid",
        help="exploration strategy (default: grid)",
    )
    run.add_argument("--budget", type=int, default=8, help="max stage-1 jobs to run")
    run.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="max simultaneous stage-1 jobs, and max parallel root-opt batches",
    )
    run.add_argument(
        "--threads",
        type=int,
        default=None,
        help="threads per polyselect / polyselect_ropt process (-t)",
    )
    run.add_argument(
        "--incr",
        type=int,
        default=None,
        help="leading-coefficient increment (-incr); polyselect defaults to 60",
    )
    run.add_argument(
        "--nq",
        type=int,
        default=None,
        help=(
            "special-q's per leading coefficient (-nq); polyselect defaults to 1000. "
            "CADO-NFS params use 64 (c60/c70) to 256 (c90)"
        ),
    )
    run.add_argument(
        "--area",
        type=float,
        default=None,
        help="sieving area for Murphy's E in stage 2 (-area); binary default 1e16",
    )
    run.add_argument(
        "--Bf",
        dest="bf",
        type=float,
        default=None,
        help="algebraic smoothness bound for Murphy's E (-Bf); binary default 1e7",
    )
    run.add_argument(
        "--Bg",
        dest="bg",
        type=float,
        default=None,
        help="rational smoothness bound for Murphy's E (-Bg); binary default 5e6",
    )
    run.add_argument(
        "--nrkeep",
        type=int,
        default=32,
        help=(
            "number of stage-1 candidates (lowest exp_E across all windows) to "
            "root-optimize; <= 0 keeps all. Match CADO-NFS's tasks.polyselect.nrkeep "
            "for the digit size when comparing. (default: 32)"
        ),
    )
    run.add_argument(
        "--nrkeep-ratio",
        type=float,
        default=None,
        # NB: argparse %-expands help strings, so a literal percent must be "%%".
        help=(
            "keep this ratio (0-1) of stage-1 candidates by exp_E for root "
            "optimization. e.g. 0.2 keeps top 20%% by exp_E. Mutually exclusive "
            "with --nrkeep when both are specified; if both given, --nrkeep-ratio "
            "takes precedence."
        ),
    )
    run.add_argument(
        "--ropteffort",
        type=float,
        default=None,
        help=(
            "root-sieve effort for the shortlist (-ropteffort); higher = more thorough. "
            "CADO-NFS params use e.g. 0.1 (c60) to 0.2 (c90); the binary defaults to 5"
        ),
    )
    run.add_argument("--seed", type=int, default=None, help="PRNG seed (random strategy)")
    run.add_argument(
        "--stage2-mode",
        choices=[m.value for m in Stage2Mode],
        default=Stage2Mode.STANDALONE.value,
        help="how stage-2 root-opt is invoked (resolved in Phase 1)",
    )
    run.set_defaults(func=_cmd_run)

    # --- best ---
    best = sub.add_parser("best", help="list best polynomials found so far")
    best.add_argument("--limit", type=int, default=10, help="rows to show")
    best.set_defaults(func=_cmd_best)

    # --- suite ---
    suite = sub.add_parser("suite", help="generate or verify a benchmark number suite")
    suite.add_argument(
        "--out",
        default="suites/calibration.json",
        help="suite file to write or verify (default: suites/calibration.json)",
    )
    suite.add_argument(
        "--verify",
        action="store_true",
        help="re-derive every number from its seed and check it, instead of generating",
    )
    suite.add_argument("--name", default="calibration", help="suite name (default: calibration)")
    suite.add_argument(
        "--digits",
        type=int,
        nargs="+",
        default=[90, 100, 110, 120, 130, 140],
        help="decimal sizes to generate (default: 90 100 110 120 130 140)",
    )
    suite.add_argument("--count", type=int, default=3, help="numbers per size (default: 3)")
    suite.add_argument(
        "--seed",
        default="rsa42/v1",
        help="master seed; changing it changes every number (default: rsa42/v1)",
    )
    suite.add_argument(
        "--force",
        action="store_true",
        help="allow replacing an existing suite that holds different numbers",
    )
    suite.set_defaults(func=_cmd_suite)

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point.

    Args:
        argv: Optional argument vector (defaults to ``sys.argv[1:]``).

    Returns:
        Process exit code.
    """
    parser = _build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
