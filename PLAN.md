# RSA-42 — Final Implementation Plan

## Objective
Open-source, async Python harness that orchestrates CADO-NFS `polyselect`/`polyselect_ropt`, parses polynomial metrics (Murphy's **E**, **alpha**, coefficients), persists them, and exposes pluggable meta-exploration strategies for GNFS polynomial selection on RSA-sized N (180–220 digits).

## Verified Environment (WSL2)
- Ubuntu 26.04 LTS, kernel 6.6.87, **16** cores, **15 GiB** RAM, 4 GiB swap
- Native ext4 home (954 GB free) — all work stays off `/mnt/c/`
- Present: git 2.53.0, Python 3.14.4, venv
- **Missing:** gcc, g++, make, cmake, libgmp-dev, libmpfr-dev, libmpc-dev, zlib1g-dev, pip
- GPU (RTX 5070 Ti) unused — polyselect is CPU-only

## Locked Decisions
- **Full** CADO-NFS build · **SQLite** storage · **two-stage** pipeline (`polyselect` → `polyselect_ropt`)

---

## Phase 0 — System Provisioning (one-time, `sudo`)
```bash
sudo apt update && sudo apt install -y build-essential cmake \
     libgmp-dev libmpfr-dev libmpc-dev zlib1g-dev python3-pip python3-venv
```
Only step requiring `sudo`.

## Phase 1 — Build & Verify CADO-NFS
1. Clone `https://gitlab.inria.fr/cado-nfs/cado-nfs.git` → `~/opt/cado-nfs` and build current `master` (no ref pin — see CADO-NFS version policy below).
2. Build: `make -j16` (wrapper drives CMake); artifacts under `build/<hostname>/`.
3. **Locate & classify the stage-2 binary.** Inspect `build/<host>/polyselect/` to determine whether root optimization is:
   - a standalone C++ binary (`polyselect_ropt`), or
   - a flag on the unified wrapper (`polyselect --ropt`), or
   - a Python wrapper (`polyselect_ropt.py`).
   `runner.py`'s stage-2 invocation is chosen from this finding — not assumed. Record the actual binary path(s) and invocation form in the README.
4. **Format research:** run both stages on a small sample N, capture real stdout/stderr, and finalize parsing regexes for coefficients (`c0..cN`, `Y0/Y1`, `skew`), `lognorm`, `alpha`, `E`, `MurphyE`. Regexes derived from actual output, not guessed.

## Phase 2 — Python Harness
Layout:
```
rsa-42/
├── pyproject.toml            # pydantic, pydantic-settings; sqlite3 = stdlib
├── .env.example              # CADO_BIN_DIR, DB_PATH, WORK_DIR (zero hardcoded paths)
├── README.md
├── .gitignore
├── LICENSE
├── src/rsa42/
│   ├── config.py             # env-driven pydantic-settings
│   ├── models.py             # PolySelectJob, PolyResult schemas
│   ├── runner.py             # asyncio subprocess: spawn→timeout→kill→cleanup
│   ├── parser.py             # pure stdout → PolyResult (decoupled from exec)
│   ├── storage.py            # SQLite persistence
│   ├── strategies/           # base class + baseline grid/random
│   └── cli.py                # entry point
└── tests/                    # parser fixtures from Phase 1 output
```
Design invariants (from TASK.md):
- Execution layer (`runner.py`) fully decoupled from extraction (`parser.py`) and strategies.
- Resilient: timeouts, `process.kill()`, temp-file cleanup — main loop never crashes/leaks.
- Type hints + docstrings throughout.
- Two-stage flow: `polyselect` (size-opt) → stage-2 root-opt (form determined in Phase 1) yields final Murphy's E as the optimization target.

### Scratch / temp-file management
- `polyselect` defaults intermediate polynomial files to system `/tmp`. `runner.py` **must** force a dedicated per-run scratch dir under `WORK_DIR` (default `$XDG_DATA_HOME/rsa42/tmp`), never `/tmp`.
- Each run gets its own subdir (e.g. `WORK_DIR/<job_id>/`); it is deleted on completion, timeout, or kill — guaranteed via `try/finally` so failures never leak files.
- `WORK_DIR` is env-driven (`.env`) with zero hardcoded paths in code.

## Phase 3 — OSS Hygiene
`README.md` (setup/usage/architecture), `.env.example`, `.gitignore`, `LICENSE`, and parser unit tests seeded from real captured output.

---

## Execution Order & Risk
- Phase 0 → 1 sequential; main cost is the build (~10–20 min on 16 cores).
- Phases 2–3 pure Python, fast.
- Single `sudo` touchpoint (Phase 0). No changes outside `~/opt` and the repo dir.

## CADO-NFS version policy — no ref pin
**Decision: don't pin, don't require tracking a specific ref.** The parser reads two
categories of output with very different stability. The `.poly` interchange fields
(`n:`, `Y0:`, `Y1:`, `c0..cN:`, `skew:`) are the on-disk polynomial format the whole
CADO-NFS pipeline reads and writes — effectively frozen for backward-compatibility.
The scoring metrics (`MurphyE`, `alpha`, `E`, `lognorm`, `exp_E`) live in
human-readable comment lines that can drift across commits, but rarely and usually
additively. A hard pin would weld the tool to one old commit and be a real adoption
barrier for an open-source project, buying little in return.

- Build current `master` (Phase 1, step 1); a wide range of commits is compatible.
- The parser fixtures under `tests/fixtures/` are captured from a representative
  build (the commit is recorded in each fixture's first line, for provenance only)
  and serve as regression tests — a format change surfaces as a failing parser test.
- Runtime safety net: the parser warns when it extracts a polynomial's coefficients
  but none of its scoring metrics, the visible symptom of a metric-line format drift.
