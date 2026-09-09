# Architecture

The harness enforces a strict separation of concerns. Each layer is independently
testable, replaceable, and unaware of the others' internals.

## Layers

| Layer | Module | Responsibility |
|-------|--------|----------------|
| Config | `rsa42.config` | Env-driven settings via `pydantic-settings`. Zero hardcoded paths. |
| Models | `rsa42.models` | `PolySelectJob`, `PolyResult`, `RunOutcome` — the contracts between layers. |
| Execution | `rsa42.runner` | Async subprocess orchestration: spawn, timeout, kill, scratch cleanup. Never interprets output. |
| Extraction | `rsa42.parser` | Pure `stdout → PolyResult`. No process/IO concerns; trivially unit-testable. |
| Persistence | `rsa42.storage` | SQLite (stdlib `sqlite3`) for jobs and results. The only module that touches the DB. |
| Strategies | `rsa42.strategies` | Pluggable coefficient-space exploration. Never spawns processes or touches the DB. |
| Driver | `rsa42.cli` | The only component that wires everything: `propose → run_stage1 → save → observe`, then `shortlist → run_ropt → save`. |

## Data Flow

```
 stage 1 — size optimization, one job per window, up to --concurrency in parallel

strategy.propose() ── PolySelectJob ──► runner.run_stage1() ── RunOutcome ──► storage.save_outcome()
        ▲                                                             │
        └──────────────────────── strategy.observe() ◄───────────────┘

 stage 2 — root optimization, once per run, over the global shortlist

all stage-1 results ──► parser.shortlist_by_exp_e(nrkeep) ──► runner.run_ropt() ──► storage.save_results()
```

The driver pumps stage-1 jobs from a strategy into an async worker pool. Each
completed job is persisted, then its outcome (the window's size-optimized
candidates and their `exp_E`) is fed back to the strategy, so adaptive
strategies can steer the remaining budget.

Once the budget is spent, every stage-1 candidate from every window is pooled,
duplicates are collapsed, and the `--nrkeep` lowest-`exp_E` polynomials are
root-optimized in one pass. The shortlist is dealt round-robin into at most
`--concurrency` batches so a single timed-out batch cannot lose the whole top of
the list. Each root-optimized result is attributed back to the job whose window
produced it (via the `### root-optimized polynomial K ###` index that
`polyselect_ropt` prints), so `rsa42 best` can still say where a winner came from.

## Two-Stage Pipeline

1. **Stage 1 — Size optimization** (`polyselect`), one subprocess per window.
   Sweeps the leading coefficient over `[admin, admax)` and emits size-optimized
   candidates with `exp_E`, `lognorm`, `skew`, and coefficients. `exp_E` is the
   expected E *after* root optimization (lognorm plus an estimated alpha);
   **lower is better**. No Murphy's E yet.

2. **Shortlist.** All stage-1 candidates are pooled and the `--nrkeep` best by
   `exp_E` are kept. This is exactly CADO-NFS's `tasks.polyselect.nrkeep`.

3. **Stage 2 — Root optimization** (`polyselect_ropt`), once per run over the
   shortlist. Sieves for root properties and outputs `alpha`, `E`, and
   **Murphy's E** — the optimization target (higher is better).

Root optimization is the expensive stage, so it is never run per window: doing
so spends it on candidates that would not survive the global cut. See
[design.md](design.md#why-root-optimize-a-global-shortlist-not-each-window).

The stage-2 form is classified as a standalone `polyselect_ropt` binary
(`--stage2-mode standalone`, the default). If a future CADO-NFS version changes
this, only `PolyselectRunner._stage2_argv` needs updating.

## Design Invariants

- **Execution is decoupled from extraction.** `runner.py` only orchestrates
  processes; `parser.py` only turns text into structured results.
- **Resilient main loop.** Timeouts, non-zero exits, and exceptions are folded
  into `RunOutcome` — a single failing job never crashes the driver.
- **Scratch stays off `/tmp`.** Each stage-1 job runs in its own
  `WORK_DIR/<job_id>/` and each root-optimization batch in
  `WORK_DIR/ropt-<id>/`. The child's `TMPDIR`/`TMP`/`TEMP` are pointed there.
  The directory is removed in a `finally` block on completion, timeout, or kill.
- **Type hints + docstrings throughout.**

## Strategies

Strategies decide how the coefficient search space is sampled. Two baselines
ship out of the box:

- **`grid`** — deterministic sweep. Partitions `[admin, admax)` into
  fixed-width windows and yields one job per window. Fully reproducible,
  finite.
- **`random`** — uniform random sampling. Draws windows at random from
  `[admin, admax)`. Unbounded; the driver limits execution via `--budget`.
  Reproducible with `--seed`.

Custom strategies subclass `rsa42.strategies.base.Strategy` and implement
`propose()` (and optionally `observe()`).

## Parser

The parser (`rsa42.parser`) is intentionally pure: it takes raw CADO-NFS stdout
and returns `PolyResult` objects. It splits output into uncommented `n:` blocks
and extracts coefficients, skew, lognorm, alpha, E, and Murphy's E using regexes
derived from real captured output.

Commented blocks (`# Raw polynomial:`, `### input polynomial`) and trailing
`### Best MurphyE so far` markers are ignored — only uncommented blocks are
genuine results. A stage-2 block's `### root-optimized polynomial K ###` header
is parsed into `PolyResult.index` (the 0-based position of its input in the
`-inputpolys` file) so the runner can attribute it to the originating job.

The parser also owns the two pure helpers the driver needs between the stages:
`shortlist_by_exp_e` (rank all candidates, drop duplicates, keep the best
`nrkeep`) and `format_polys` (render candidates back into the `.poly`
interchange format that `polyselect_ropt -inputpolys` reads).

Fixtures under `tests/fixtures/` are real captured output from a representative
CADO-NFS build (commit `69ced0b19`, recorded in each fixture's first line for
provenance — not a required ref; see [design.md](design.md#why-not-pin-cado-nfs)).
They serve as regression tests: a format change surfaces as a failing parser
test, at which point the fixtures are re-captured and the regexes re-validated.
