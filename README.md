# RSA-42

Async Python harness for GNFS polynomial selection on RSA-sized integers (180–220 digits).

Wraps [CADO-NFS](https://gitlab.inria.fr/cado-nfs/cado-nfs) `polyselect` / `polyselect_ropt` with an orchestration layer that runs the two-stage pipeline concurrently, parses polynomial metrics (Murphy's **E**, **alpha**, coefficients), persists results to SQLite, and exposes pluggable strategies for searching the coefficient space.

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
    --strategy grid --budget 8 --concurrency 4

# 5. Query results
rsa42 best --limit 5
```

## What it does

Finding a good polynomial pair `(f, g)` for the General Number Field Sieve is a search over a high-dimensional coefficient space. CADO-NFS provides the sieving tools; this harness automates the search:

1. A **strategy** partitions or samples the coefficient search space, emitting jobs.
2. Each job runs the **two-stage pipeline** concurrently: size optimization (`polyselect`) then root optimization (`polyselect_ropt`).
3. **Parser** extracts metrics from raw output — Murphy's E, alpha, lognorm, skew, coefficients.
4. **Storage** persists everything to SQLite for cross-run comparison.
5. The strategy **observes** each outcome and adapts subsequent proposals.

Strategies ship as pluggable baselines (`grid`, `random`). Custom strategies subclass `Strategy` and implement `propose()` / `observe()`.

## Project structure

```
src/rsa42/
├── config.py           # env-driven settings (pydantic-settings)
├── models.py           # PolySelectJob, PolyResult, RunOutcome
├── runner.py           # async subprocess orchestration
├── parser.py           # pure stdout → PolyResult extraction
├── storage.py          # SQLite persistence
├── strategies/         # pluggable exploration (grid, random)
└── cli.py              # entry point — wires everything together
```

## Documentation

| Document | Contents |
|----------|----------|
| [Setup](doc/setup.md) | System packages, CADO-NFS build, Python env, configuration |
| [Architecture](doc/architecture.md) | Layers, data flow, design invariants, strategies, parser |
| [CLI Reference](doc/cli-reference.md) | All `run` / `best` flags with examples |
| [Configuration](doc/configuration.md) | Environment variables, scratch management |
| [Development](doc/development.md) | Testing, linting, adding strategies/parser fields |
| [Design](doc/design.md) | Rationale for key decisions |

## Requirements

- Linux (developed on WSL2 Ubuntu 26.04)
- Python >= 3.11
- CADO-NFS (built from source; see [Setup](doc/setup.md))

Runtime dependencies: `pydantic`, `pydantic-settings`. Dev dependencies: `pytest`, `pytest-asyncio`, `ruff`, `mypy`.

## Testing

```bash
pytest                    # 23 pass, 6 skip (POSIX-only runner tests)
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
