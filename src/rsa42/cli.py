"""Command-line entry point: the driver that wires the harness together.

The CLI is the only component that knows about all the others. It owns the
control flow the design keeps out of the individual layers:

    strategy.propose() -> runner.run_job() -> storage.save_outcome()
                                           -> strategy.observe()

Strategies never spawn processes or touch the database; the runner never selects
coefficient windows; storage never executes anything. This module composes them.

Two subcommands are provided:

    * ``run``  -- drive a strategy through the runner for a bounded job budget,
      persisting every outcome and reporting the best Murphy's E found.
    * ``best`` -- query the database for the globally best polynomials so far.

Concurrency is bounded by ``--concurrency``: jobs are pumped from the (possibly
unbounded) strategy into an :mod:`asyncio` worker pool so at most N run at once.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Iterator

from .config import ConfigError, Settings, get_settings
from .models import JobStatus, PolySelectJob, RunOutcome
from .runner import PolyselectRunner, Stage2Mode
from .storage import Storage
from .strategies import STRATEGIES, Strategy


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
        "ropteffort": args.ropteffort,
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
    """Pump up to ``budget`` jobs through the runner at ``concurrency`` width.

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
                outcome = await runner.run_job(item)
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


def _report_outcome(outcome: RunOutcome) -> None:
    """Print a one-line summary of a completed job's outcome."""
    best = outcome.best
    if best is not None and best.murphy_e is not None:
        detail = f"MurphyE={best.murphy_e:.3e}"
    elif outcome.error:
        detail = outcome.error
    else:
        detail = "no polynomial parsed"
    dur = f"{outcome.duration_s:.1f}s" if outcome.duration_s is not None else "?"
    print(f"[{outcome.status.value:>9}] {outcome.job_id[:8]} ({dur})  {detail}")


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
    runner = PolyselectRunner(settings, stage2_mode=stage2_mode)
    storage = Storage(settings)

    outcomes = asyncio.run(
        _drive(
            strategy,
            runner,
            storage,
            budget=args.budget,
            concurrency=args.concurrency,
        )
    )

    completed = sum(1 for o in outcomes if o.status is JobStatus.COMPLETED)
    scored = [o.best for o in outcomes if o.best is not None]
    print(f"\nDone: {completed}/{len(outcomes)} completed, {len(scored)} scored polynomials.")
    best = max(
        (b for b in scored if b.murphy_e is not None),
        key=lambda b: b.murphy_e,  # type: ignore[arg-type,return-value]
        default=None,
    )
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
    run.add_argument("--budget", type=int, default=8, help="max jobs to run")
    run.add_argument("--concurrency", type=int, default=4, help="max simultaneous jobs")
    run.add_argument("--threads", type=int, default=None, help="threads per job (-t)")
    run.add_argument(
        "--ropteffort",
        type=int,
        default=None,
        help="stage-2 root-sieve effort (-ropteffort); higher = more thorough root-opt",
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
