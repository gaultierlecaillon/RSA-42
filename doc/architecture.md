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
| Driver | `rsa42.cli` | The only component that wires everything: `propose → run → save → observe`. |

## Data Flow

```
strategy.propose() ── PolySelectJob ──► runner.run_job() ── RunOutcome ──► storage.save_outcome()
        ▲                                                          │
        └──────────────────── strategy.observe() ◄────────────────┘
```

The driver pumps jobs from a strategy into an async worker pool. Each completed
job is persisted, then its outcome is fed back to the strategy. Adaptive
strategies can steer subsequent proposals based on observed results.

## Two-Stage Pipeline

Each job runs CADO-NFS in two stages:

1. **Stage 1 — Size optimization** (`polyselect`): finds algebraic polynomial
   candidates by sweeping the leading-coefficient search space. Outputs
   `exp_E`, `lognorm`, `skew`, and coefficients. No Murphy's E yet.

2. **Stage 2 — Root optimization** (`polyselect_ropt`): takes the best stage-1
   candidates and sieves for root properties. Outputs `alpha`, `E`, and
   **Murphy's E** — the optimization target.

The stage-2 form is classified as a standalone `polyselect_ropt` binary
(`--stage2-mode standalone`, the default). If a future CADO-NFS version changes
this, only `PolyselectRunner._stage2_argv` needs updating.

## Design Invariants

- **Execution is decoupled from extraction.** `runner.py` only orchestrates
  processes; `parser.py` only turns text into structured results.
- **Resilient main loop.** Timeouts, non-zero exits, and exceptions are folded
  into `RunOutcome` — a single failing job never crashes the driver.
- **Scratch stays off `/tmp`.** Each job runs in its own `WORK_DIR/<job_id>/`
  subdirectory. The child's `TMPDIR`/`TMP`/`TEMP` are pointed there. The
  directory is removed in a `finally` block on completion, timeout, or kill.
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
genuine results.

Fixtures under `tests/fixtures/` are real captured output from the pinned
CADO-NFS build (`69ced0b19`). Changing the pinned ref requires re-capturing
fixtures and re-validating regexes.
