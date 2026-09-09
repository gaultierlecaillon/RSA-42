# Development

## Project layout

```
rsa-42/
├── pyproject.toml              # build config, deps, tool settings
├── .env.example                # copy to .env
├── src/rsa42/
│   ├── __init__.py
│   ├── config.py               # env-driven pydantic-settings
│   ├── models.py               # PolySelectJob, PolyResult, RunOutcome
│   ├── runner.py               # async subprocess orchestration
│   ├── parser.py               # pure stdout → PolyResult
│   ├── storage.py              # SQLite persistence
│   ├── strategies/
│   │   ├── base.py             # abstract Strategy interface
│   │   ├── grid.py             # deterministic grid sweep
│   │   └── random.py           # random sampling
│   └── cli.py                  # entry point, wires everything
├── tests/
│   ├── fixtures/
│   │   ├── polyselect_size.txt  # real stage-1 output (pinned build)
│   │   └── polyselect_root.txt  # real stage-2 output (pinned build)
│   ├── test_parser.py
│   ├── test_runner.py
│   ├── test_storage.py
│   ├── test_strategies.py
│   └── test_drive.py
└── doc/
    ├── setup.md
    ├── architecture.md
    ├── cli-reference.md
    ├── configuration.md
    ├── development.md          # this file
    └── design.md
```

## Testing

```bash
pytest                          # run all tests
pytest tests/test_parser.py -v  # parser only
pytest -k "not subprocess"      # skip POSIX-only runner tests
```

Tests are organized by layer:

- **`test_parser.py`** — pure extraction against real fixtures, plus the
  shortlist ranking and `.poly` rendering helpers. Cross-platform.
- **`test_runner.py`** — argv construction (cross-platform) + stage-1 and
  root-optimization subprocess orchestration, including attribution of
  root-optimized results to their originating job (POSIX only, skipped on
  Windows).
- **`test_storage.py`** — SQLite round-trips with RSA-sized big integers.
- **`test_strategies.py`** — grid tiling, random reproducibility, range validation.
- **`test_drive.py`** — concurrency/budget/observe contract of the stage-1 pump,
  and the global shortlist → root-optimization pipeline.

## Linting & type checking

```bash
ruff check src/ tests/          # lint
mypy src/rsa42/                 # types
```

Both must pass before merging. Configuration is in `pyproject.toml`.

## Adding a strategy

1. Create `src/rsa42/strategies/mystrategy.py`.
2. Subclass `Strategy`, implement `propose()` and optionally `observe()`.
3. Register in `src/rsa42/strategies/__init__.py`:
   ```python
   from .mystrategy import MyStrategy
   STRATEGIES["mystrategy"] = MyStrategy
   ```
4. Add tests in `tests/test_strategies.py`.

The strategy receives `RunOutcome` objects via `observe()` after each completed
job. Adaptive strategies can use this to steer subsequent proposals.

## Adding parser support for new fields

1. Add the field to `PolyResult` in `src/rsa42/models.py`.
2. Add a regex pattern in `src/rsa42/parser.py`.
3. Wire the regex in `_parse_block()`.
4. Add a fixture under `tests/fixtures/` with real captured output.
5. Add an assertion in `tests/test_parser.py`.
