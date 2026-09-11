# RSA-42 Documentation

This is the entry point for the RSA-42 docs. If you don't know where to start,
start here.

## What RSA-42 is, in one paragraph

RSA-42 is an async Python harness that automates **GNFS polynomial selection** —
the search for a good algebraic polynomial pair `(f, g)` used to factor
RSA-sized integers (180–220 digits). It doesn't do the math itself: it wraps the
[CADO-NFS](https://gitlab.inria.fr/cado-nfs/cado-nfs) `polyselect` /
`polyselect_ropt` binaries and adds the orchestration around them — sweeping
size optimization concurrently, root-optimizing a global shortlist, parsing the
quality metrics (Murphy's **E**, **alpha**, coefficients), saving results to
SQLite, and steering the search with pluggable strategies.

## The mental model

Everything in the codebase is one of six layers, wired together by a driver.
Understanding this diagram is enough to find your way around any file:

```
  ── stage 1, once per window (many in parallel) ──────────────────────────────

  strategy.propose()  ──►  a PolySelectJob (a slice of the coefficient space)
                                    │
                                    ▼
                          runner.run_stage1()  ──►  polyselect (size-opt)
                                    │
                                    ▼
                          parser  ──►  size-optimized PolyResults, scored by exp_E
                                    │
                                    ▼
                          storage  ──►  saves the outcome to SQLite
                                    │
                                    ▼
                          strategy.observe()  ──►  strategy adapts its next proposal

  ── stage 2, once per run ────────────────────────────────────────────────────

  parser.shortlist_by_exp_e()  ──►  best --nrkeep candidates across ALL windows
                                    │
                                    ▼
                          runner.run_ropt()  ──►  polyselect_ropt (root-opt → Murphy's E)
                                    │
                                    ▼
                          storage  ──►  saves the scored polynomials, tagged with
                                        the window (job) each one came from
```

The one rule that explains most design choices: **each layer is ignorant of the
others' internals.** The runner never parses; the parser never spawns a process;
strategies never touch the database. See [architecture.md](architecture.md) for
the full breakdown.

## Where to start, by goal

**"I just want to run it."**
→ [setup.md](setup.md) to install CADO-NFS and the Python env, then the
[Quick start in the README](../README.md#quick-start), then
[cli-reference.md](cli-reference.md) for the flags.

**"I want to understand how it's built."**
→ [architecture.md](architecture.md) for the layers and data flow, then
[design.md](design.md) for *why* it's built that way.

**"I want to change or extend it."**
→ [development.md](development.md) for the project layout, tests, and
step-by-step recipes for adding a strategy or a new parser field.

**"Something isn't working / I need to configure paths."**
→ [configuration.md](configuration.md) for every environment variable and how
scratch directories are managed.

## All documents

| Document | Read it when you want to… |
|----------|---------------------------|
| [setup.md](setup.md) | Install system packages, build CADO-NFS, create the Python env, and point `.env` at your build. |
| [cli-reference.md](cli-reference.md) | Look up every `rsa42 run` / `rsa42 best` flag, with examples and sample output. |
| [configuration.md](configuration.md) | Understand the environment variables (`CADO_BIN_DIR`, `DB_PATH`, `WORK_DIR`, timeouts) and scratch handling. |
| [architecture.md](architecture.md) | See the layers, data flow, the two-stage pipeline, and the design invariants. |
| [design.md](design.md) | Understand the rationale: why GNFS, why CADO-NFS, why async, why SQLite, why not pin CADO-NFS. |
| [development.md](development.md) | Find the file layout, run the tests, and follow recipes for extending strategies/parser. |
| [baseline.md](baseline.md) | See the controlled comparison against `cado-nfs.py` at equal parameters (c60/c70/c90), the parameter mapping, the first strategy and shortlist experiments, and how to reproduce them. |
| [workplan.md](workplan.md) | Start the research work: the claim, the six research axes with gates and kill criteria, and the ordered task list by phase (P0 to P6) with schedule and dependencies. |
| [literature-review.md](literature-review.md) | Check what is already published on polynomial selection, the numbered source table cited by the work plan, and the counterevidence that narrowed each axis. |

There is also a [PLAN.md](../PLAN.md) at the repo root — the original
implementation plan — and two earlier planning documents,
[discovery-plan.md](discovery-plan.md) and
[ingredients-deep-dive.md](ingredients-deep-dive.md), which were merged into
[workplan.md](workplan.md). All three are historical context, not current
reference material; the docs above are the source of truth.

## A suggested first read-through

If you want the whole picture in order, read:

1. This page (you're here).
2. [architecture.md](architecture.md) — the shape of the system.
3. [design.md](design.md) — why it has that shape.
4. [setup.md](setup.md) + [cli-reference.md](cli-reference.md) — how to actually use it.
5. [development.md](development.md) — how to work on it.
