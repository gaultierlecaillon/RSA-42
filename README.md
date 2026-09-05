# RSA-42

An asynchronous Python harness that orchestrates [CADO-NFS](https://gitlab.inria.fr/cado-nfs/cado-nfs)
polynomial selection for the General Number Field Sieve (GNFS) on RSA-sized `N`
(180–220 digits). It drives the two-stage `polyselect` → root-optimization
pipeline, parses the resulting polynomial metrics (Murphy's **E**, **alpha**,
coefficients, skewness, lognorm), persists them to SQLite, and exposes pluggable
meta-exploration strategies for searching the coefficient space.

> **Status:** Phases 0 and 2 complete (system provisioning + Python harness).
> Phase 1 (build CADO-NFS and validate parser/stage-2 against *real* output) is
> pending — see [Phase 1 validation](#phase-1-validation-pending) below.

## Architecture

The harness is built around a strict separation of concerns so each layer stays
independently testable and replaceable:

| Layer | Module | Responsibility |
|-------|--------|----------------|
| Config | `rsa42.config` | Env-driven settings (`pydantic-settings`); zero hardcoded paths. |
| Models | `rsa42.models` | `PolySelectJob`, `PolyResult`, `RunOutcome` schemas — the contracts between layers. |
| Execution | `rsa42.runner` | Async subprocess orchestration: spawn → timeout → kill → scratch cleanup. Never interprets output. |
| Extraction | `rsa42.parser` | Pure `stdout → PolyResult`. No process/IO concerns; trivially unit-testable. |
| Persistence | `rsa42.storage` | SQLite (stdlib `sqlite3`) for jobs and results. The only module that touches the DB. |
| Strategies | `rsa42.strategies` | Pluggable exploration (`base` + `grid`/`random` baselines). Never spawns processes or touches the DB. |
| Driver | `rsa42.cli` | The only component that wires the others: `propose → run_job → save_outcome → observe`. |

Data flow:

```
strategy.propose() ── PolySelectJob ──► runner.run_job() ── RunOutcome ──► storage.save_outcome()
        ▲                                                          │
        └──────────────────── strategy.observe() ◄────────────────┘
```

### Design invariants

- **Execution is decoupled from extraction.** `runner.py` only orchestrates
  processes; `parser.py` only turns text into structured results. Neither knows
  about the other's internals.
- **Resilient main loop.** Every stage runs under a wall-clock timeout; on expiry
  the process is killed and reaped. Per-run scratch is removed in a `finally`
  block so a crash / timeout / kill can never leak files. A single failing job is
  folded into a `RunOutcome` and never propagates an exception that would crash
  the driver.
- **Scratch stays off `/tmp`.** Each job runs in its own subdir under `WORK_DIR`;
  the child's `TMPDIR`/`TMP`/`TEMP` are pointed there so CADO-NFS intermediate
  files never land in the system temp.
- **Type hints + docstrings throughout.**

## Requirements

- Linux (developed/verified on WSL2 Ubuntu 26.04, 16 cores, 15 GiB RAM).
- Python ≥ 3.11.
- A built CADO-NFS (see Phase 1) providing `polyselect` and the stage-2
  root-optimization tool.
- Runtime Python deps: `pydantic`, `pydantic-settings` (`sqlite3` is stdlib).

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'      # runtime + pytest / pytest-asyncio

cp .env.example .env         # then edit paths for your machine
```

Configuration is entirely environment-driven (via `.env` or real env vars):

| Variable | Meaning | Default |
|----------|---------|---------|
| `CADO_BIN_DIR` | Directory holding the built CADO-NFS binaries. | `/home/gaultier/opt/cado-nfs/build/bin` |
| `DB_PATH` | SQLite database file. | `/home/gaultier/rsa-42/rsa42.db` |
| `WORK_DIR` | Root of per-run scratch space (never `/tmp`). | `/home/gaultier/rsa-42/tmp` |
| `DEFAULT_TIMEOUT_S` | Per-stage wall-clock timeout (seconds). | `600` |

## Usage

Drive a strategy through the pipeline:

```bash
rsa42 run -n <decimal N> --degree 6 \
    --admin 0 --admax 100000 --window 10000 \
    --strategy grid --budget 8 --concurrency 4 --threads 2
```

Key `run` options:

- `--strategy {grid,random}` — exploration strategy (default `grid`).
- `--budget` — max jobs to execute (bounds unbounded strategies like `random`).
- `--concurrency` — max jobs running simultaneously.
- `--seed` — PRNG seed for the `random` strategy (reproducibility).
- `--stage2-mode {standalone,flag,python}` — how stage-2 root-opt is invoked
  (resolved in Phase 1; see below).

Query the best polynomials found so far (across all runs):

```bash
rsa42 best --limit 10
```

## Testing

```bash
pytest
```

Parser unit tests live under `tests/`. They currently exercise the parser
against representative CADO-NFS-style output; once Phase 1 captures *real* output
from the pinned build, the fixtures should be reseeded from it (see below).

## Phase 1 validation (pending)

Two pieces of the harness are deliberately provisional until CADO-NFS is built
and its real output is captured:

1. **`parser.py` regexes** are derived from CADO-NFS's documented polynomial
   file format and typical `polyselect` log lines. They **must** be re-validated
   against real captured output from the pinned build and the test fixtures
   reseeded from it.
2. **Stage-2 invocation** (`runner.Stage2Mode`) is a structured placeholder. Phase 1
   must classify the actual stage-2 artifact as one of `standalone`
   (`polyselect_ropt` binary), `flag` (`polyselect --ropt`), or `python`
   (`polyselect_ropt.py`), and the default wired accordingly. Only
   `PolyselectRunner._stage2_argv` should need to change.

### Reproducibility — CADO-NFS ref pinning

CADO-NFS `master` moves frequently and `polyselect` log formats / CLI flags can
change between commits, which would silently break the parser regexes. Phase 1
therefore pins a specific tag or commit immediately after cloning and records the
exact ref (tag + resolved commit hash) here and in the build script. The parser
fixtures are valid only for the pinned ref; bumping it requires re-capturing
output and re-validating the regexes.

- **Pinned CADO-NFS ref:** _to be recorded in Phase 1._
- **Resolved commit hash:** _to be recorded in Phase 1._
- **Stage-2 form found:** _to be recorded in Phase 1._

## License

[MIT](./LICENSE)
