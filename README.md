# RSA-42

Async Python harness for GNFS polynomial selection on RSA-sized integers (180–220 digits).

Wraps [CADO-NFS](https://gitlab.inria.fr/cado-nfs/cado-nfs) `polyselect` / `polyselect_ropt` with an orchestration layer that sweeps size optimization concurrently, root-optimizes a global shortlist of the best candidates, parses polynomial metrics (Murphy's **E**, **alpha**, coefficients), persists results to SQLite, and exposes pluggable strategies for searching the coefficient space.

## Quick start

```bash
# 1. System packages (one-time, Ubuntu/WSL2)
sudo apt install -y build-essential cmake libgmp-dev libmpfr-dev libmpc-dev zlib1g-dev

# 2. Build CADO-NFS (~10-20 min on 16 cores)
git clone https://gitlab.inria.fr/cado-nfs/cado-nfs.git ~/opt/cado-nfs
cd ~/opt/cado-nfs && make -j$(nproc)

# 3. Python setup
git clone <this-repo> && cd rsa-42
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
cp .env.example .env   # edit CADO_BIN_DIR to match your build

# 4. Run
rsa42 run \
    -n 353493749731236273014678071260920590602836471602131 \
    --degree 6 -P 2000 \
    --admin 0 --admax 100000 --window 12500 \
    --strategy grid --budget 8 --concurrency 4 \
    --nrkeep 16 --ropteffort 0.2

# 5. Query results
rsa42 best --limit 5

# 6. Check the benchmark numbers reproduce from their committed seeds
rsa42 suite --verify
```

## Background

RSA security rests on an asymmetry: multiplying two large primes `p × q = N` is
easy, but recovering `p` and `q` from `N` alone is hard. "RSA-sized" here means
`N` of **180–220 decimal digits** (~600–730 bits). The fastest known algorithm to
factor numbers that large is the **General Number Field Sieve (GNFS)**.

This project does not implement GNFS and does not break RSA. It automates **one
early sub-step** of GNFS — *polynomial selection* — closer to tuning an engine
before a race than running the race.

**Why polynomials?** GNFS reduces "factor `N`" to generating many numbers with a
special smoothness property, and to produce candidates it needs a pair of
polynomials `(f, g)` linked to `N`. Many valid pairs exist, and the choice
matters enormously: a good pair versus a mediocre one can be the difference
between the downstream sieving stage taking days versus weeks. So it pays to
spend compute up front hunting for a good one.

**Scoring a pair.** Quality is summarized by **Murphy's E** — a single figure of
merit estimating how productive a pair will be during sieving. Higher is better,
and only relative comparison matters (typical values look like `7.487e-06`).
Supporting metrics — **alpha** (root properties) and **lognorm** (coefficient
size) — inform the intuition, but Murphy's E is the quantity you maximize.

**The search.** The coefficients of `f` are the knobs, so finding a good pair is
a search over a high-dimensional coefficient space — far too large to enumerate.
In practice you pick a range for the leading coefficient (`--admin`/`--admax`)
and, for each candidate, run a two-stage optimization: **size optimization**
(`polyselect`, cheap, rough `exp_E` score) then **root optimization**
(`polyselect_ropt`, which produces the real Murphy's E). CADO-NFS implements both
stages; the math lives entirely there.

If you come from ML, the closest analogy is a **hyperparameter search framework**
(think a tiny Optuna/Ray Tune): the "training run" being parallelized is a
CADO-NFS subprocess, and the "validation metric" is Murphy's E.

## What it does

This project is the **orchestration harness** around those CADO-NFS binaries —
engineering, not number theory. The search is embarrassingly parallel, so the
harness runs candidates concurrently, scores them, and keeps the winners:

1. A **strategy** partitions or samples the coefficient search space, emitting jobs.
2. Each job runs **size optimization** (`polyselect`) over its window, concurrently with the others. The **parser** extracts every candidate's coefficients and its `exp_E` (expected E after root optimization; lower is better).
3. The strategy **observes** each outcome and can adapt subsequent proposals.
4. Once the budget is spent, the best `--nrkeep` candidates across *all* windows are **root-optimized** (`polyselect_ropt`) in one pass, producing the real Murphy's E. This is the same shape as CADO-NFS's own driver (`tasks.polyselect.nrkeep`): the expensive stage is never spent on candidates that would not survive the global cut.
5. **Storage** persists everything to SQLite for cross-run comparison (`rsa42 best` ranks by Murphy's E).

On top of the raw binaries it adds concurrency (`--concurrency`, bounded by
`--budget`), resilience (per-process timeouts, killed runaways, and guaranteed
scratch cleanup — one failing job never sinks the run), persistence, and a
pluggable search strategy. Strategies ship as baselines (`grid` deterministic
sweep, `random` sampling); the `observe()` hook exists so an adaptive strategy
can steer toward promising regions. Custom strategies subclass `Strategy` and
implement `propose()` / `observe()`.

**What it is not:** it does not break RSA or factor anything on its own.
Polynomial selection is one prep step — the expensive GNFS stages (sieving,
linear algebra, square root) are not implemented here, and without CADO-NFS the
harness does nothing. Realistically it is a research/learning tool for one
tunable stage, not a threat to any real key.

## Project structure

```
src/rsa42/
├── config.py           # env-driven settings (pydantic-settings)
├── models.py           # PolySelectJob, PolyResult, RunOutcome, Suite
├── runner.py           # async subprocess orchestration + CPU accounting
├── parser.py           # pure stdout → PolyResult extraction
├── storage.py          # SQLite persistence
├── suites.py           # reproducible benchmark numbers from committed seeds
├── strategies/         # pluggable exploration (grid, random)
└── cli.py              # entry point — wires everything together

suites/
└── calibration.json    # 3 seeded semiprimes each at c90 ... c140
```

## Documentation

Start at the **[documentation index](doc/README.md)** — it gives an overview, a
mental model of the system, and "where to start" reading paths by goal.

| Document | Contents |
|----------|----------|
| [Index](doc/README.md) | Overview, mental model, and where to start by goal |
| [Setup](doc/setup.md) | System packages, CADO-NFS build, Python env, configuration |
| [Architecture](doc/architecture.md) | Layers, data flow, design invariants, strategies, parser |
| [CLI Reference](doc/cli-reference.md) | All `run` / `best` / `suite` flags, CPU accounting, with examples |
| [Configuration](doc/configuration.md) | Environment variables, scratch management |
| [Development](doc/development.md) | Testing, linting, adding strategies/parser fields |
| [Design](doc/design.md) | Rationale for key decisions |
| [Baseline](doc/baseline.md) | Controlled comparison against `cado-nfs.py` at equal parameters (c60/c70/c90), plus strategy and shortlist experiments |

## Requirements

- Linux (developed on WSL2 Ubuntu 26.04)
- Python >= 3.11
- CADO-NFS (built from source; see [Setup](doc/setup.md))

Runtime dependencies: `pydantic`, `pydantic-settings`. Dev dependencies: `pytest`, `pytest-asyncio`, `ruff`, `mypy`.

## Testing

```bash
pytest                    # 30 pass, 8 skip on Windows (POSIX-only runner tests run under WSL)
ruff check src/ tests/    # lint
mypy src/rsa42/           # types
```

Parser tests run against real captured CADO-NFS output (fixtures under
`tests/fixtures/`).

## CADO-NFS output format

The parser reads two categories of CADO-NFS output. The `.poly` interchange
fields (`n:`, `Y0:`, `Y1:`, `c0..cN:`, `skew:`) are the on-disk polynomial
format the whole pipeline reads and writes — effectively frozen for
backward-compatibility. The scoring metrics (`MurphyE`, `alpha`, `E`, `lognorm`,
`exp_E`) live in human-readable comment lines that can drift across CADO-NFS
versions, usually additively.

This project does **not** pin a CADO-NFS ref: builds across a wide range of
commits are compatible. The fixtures under `tests/fixtures/` are captured from a
representative build (the commit is recorded in each fixture's first line) and
serve as regression tests — a format change surfaces as a failing parser test.
As a runtime safety net, the parser warns when it extracts a polynomial's
coefficients but none of its scoring metrics, which is the visible symptom of a
metric-line format change.

## License

[MIT](LICENSE)
