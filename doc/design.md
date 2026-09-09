# Design Decisions

## Why GNFS polynomial selection?

The General Number Field Sieve is the fastest known algorithm for factoring
integers larger than ~100 digits. Its efficiency depends critically on the
quality of the algebraic polynomial pair `(f, g)`. Finding a good polynomial is
an expensive search over a high-dimensional coefficient space — CADO-NFS
provides the tools, but orchestrating them at scale requires automation.

## Why CADO-NFS?

CADO-NFS is the reference open-source GNFS implementation. Its `polyselect` and
`polyselect_ropt` binaries handle the two-stage polynomial selection pipeline.
This harness does not reimplement any of the sieving or root-optimization logic;
it wraps CADO-NFS with orchestration, persistence, and exploration strategies.

## Why async Python?

Polyselect jobs are independent and I/O-bound (subprocess spawn + wait). An
async event loop with a bounded worker pool gives natural concurrency control
without thread management overhead. `asyncio.Semaphore` enforces the
`--concurrency` limit; `asyncio.Queue` feeds jobs to workers.

## Why SQLite?

- Zero infrastructure: no server, no config file, a single `.db` file.
- Stdlib `sqlite3` — no extra dependency.
- Adequate for the write pattern: one row per job, one row per parsed polynomial.
- `best_results()` is a single indexed query (`ORDER BY murphy_e DESC`).

Big integers (`N`, `Y0`, `Y1`, coefficients) are stored as `TEXT` to avoid
SQLite's 64-bit integer ceiling. Python handles the conversion transparently.

## Why decouple parsing from execution?

By isolating all regex logic in `parser.py` and making it a pure text→model
function:

- Parser tests run against fixtures without spawning any process.
- A CADO-NFS output-format change only touches `parser.py` and the fixtures.
- The runner never needs to know what "Murphy's E" means.

## Why not pin CADO-NFS?

An earlier iteration pinned a specific CADO-NFS ref out of a fear that any commit
could break the parser. In practice the fragility is far narrower than that, and
pinning imposed a real cost on anyone cloning the project (build a specific old
commit, or nothing runs).

The output splits into two categories with very different stability:

- **`.poly` interchange fields** (`n:`, `Y0:`, `Y1:`, `c0..cN:`, `skew:`) are the
  on-disk polynomial format the whole CADO-NFS pipeline reads and writes.
  Changing them is a breaking change for all of CADO-NFS, so they are effectively
  frozen. The regexes matching them are safe across a wide commit range.
- **Scoring-metric comment lines** (`MurphyE`, `alpha`, `E`, `lognorm`, `exp_E`)
  are human-readable logs, not a contract. These are the only realistically
  fragile surface, and changes there tend to be additive.

So instead of pinning we:

- Build from current CADO-NFS, not a frozen ref.
- Keep the fixtures as regression tests — a format change surfaces as a failing
  parser test.
- Emit a **runtime warning** when the parser extracts a polynomial's
  coefficients but none of its scoring metrics. That is the exact, visible
  symptom of a metric-line format drift, and it is version-agnostic — it catches
  the silent-failure case without welding the tool to one commit.

## Why root-optimize a global shortlist, not each window?

An earlier iteration ran both stages back to back inside each job: size-optimize
a window, then immediately root-optimize that window's own candidates. That is
the wrong order for a search whose expensive stage is root optimization.

Polynomial quality across leading-coefficient windows is essentially noise with
a heavy tail, so most windows produce candidates nowhere near the global best.
Per-window root optimization spends the root sieve on all of them. CADO-NFS's
own driver instead pools every stage-1 candidate, keeps the best `nrkeep` by
`exp_E`, and root-optimizes only those. The harness now does the same: stage 1
is swept over every window first, then `polyselect_ropt` runs once over the
`--nrkeep` lowest-`exp_E` candidates.

The per-window form was removed rather than kept as an option. It is strictly
worse at equal budget, it doubled the code paths to test and document, and the
one argument for it — an adaptive strategy wanting Murphy's E per window before
proposing the next one — is weak: `exp_E` is already available per window from
stage 1, it is what CADO ranks on, and it is what `observe()` receives. The
stage boundary is explicit in the runner (`run_stage1` / `run_ropt`) and the
composition lives in the driver, so a different policy is a driver change, not a
runner change.

## Stage-2 form

Phase 1 resolved stage-2 as a standalone `polyselect_ropt` binary invoked with
`-inputpolys <file>`. The `Stage2Mode` enum retains `FLAG` and `PYTHON`
alternatives so a future CADO-NFS change only touches one method
(`_stage2_argv`), not the entire pipeline.
