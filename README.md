# RSA-42

Async Python harness for GNFS polynomial selection on RSA-sized integers (180–220 digits).

Wraps [CADO-NFS](https://gitlab.inria.fr/cado-nfs/cado-nfs) `polyselect` / `polyselect_ropt` with an orchestration layer that runs the two-stage pipeline concurrently, parses polynomial metrics (Murphy's **E**, **alpha**, coefficients), persists results to SQLite, and exposes pluggable strategies for searching the coefficient space.

## Quick start

```bash
# 1. System packages (one-time, Ubuntu/WSL2)
sudo apt install -y build-essential cmake libgmp-dev libmpfr-dev libmpc-dev zlib1g-dev

# 2. Build CADO-NFS (~10-20 min on 16 cores)
git clone https://gitlab.inria.fr/cado-nfs/cado-nfs.git ~/opt/cado-nfs
cd ~/opt/cado-nfs && git checkout 69ced0b19 && make -j$(nproc)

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

- Linux (developed on WSL2 Ubuntu 26.04, 16 cores, 15 GiB RAM)
- Python >= 3.11
- CADO-NFS (pinned at `69ced0b19`)

Runtime dependencies: `pydantic`, `pydantic-settings`. Dev dependencies: `pytest`, `pytest-asyncio`, `ruff`, `mypy`.

## Testing

```bash
pytest                    # 23 pass, 6 skip (POSIX-only runner tests)
ruff check src/ tests/    # lint
mypy src/rsa42/           # types
```

Parser tests run against real captured output from the pinned CADO-NFS build
(fixtures under `tests/fixtures/`).

## Reproducibility

CADO-NFS `master` moves frequently and `polyselect` output formats can change
between commits. This project pins a specific ref (`69ced0b19`) so that:

- Parser regexes remain valid indefinitely.
- Fixtures are reproducible from real output.
- A fresh clone builds the exact same CADO-NFS.

The pinned ref is recorded in the fixtures' first line and in the build instructions. Bumping the ref requires re-capturing fixtures and re-validating regexes.

## License

[MIT](LICENSE)
