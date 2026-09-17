# CLI Reference

The `rsa42` entry point is registered in `pyproject.toml` and exposes two
subcommands: `run` and `best`.

## `rsa42 run`

Drive a strategy through the two-stage polyselect pipeline: size-optimize every
window, then root-optimize the global shortlist.

```
rsa42 run -n <N> --degree <d> -P <P> --admin <lo> --admax <hi> --window <w> [options]
```

### Required arguments

| Flag | Description |
|------|-------------|
| `-n` | Integer to factor (decimal string, RSA-sized). |
| `-d` / `--degree` | Algebraic polynomial degree. |
| `-P` / `--p` | Prime bound for the degree-1 coeff of `g(x)`. The leading coeff of `g` has two prime factors in `[P, 2P]`. Required by `polyselect`. |
| `--admin` | Lower bound of the leading-coefficient search range. |
| `--admax` | Upper bound (exclusive) of the search range. |
| `--window` | Per-job coefficient window width. The strategy tiles/samples `[admin, admax)` in windows of this width. |

### Optional arguments

| Flag | Default | Description |
|------|---------|-------------|
| `--strategy` | `grid` | Exploration strategy: `grid` or `random`. |
| `--budget` | `8` | Max stage-1 jobs to execute. Bounds unbounded strategies like `random`. |
| `--concurrency` | `4` | Max stage-1 jobs running simultaneously, and max parallel root-optimization batches. |
| `--threads` | (none) | Worker threads per `polyselect` / `polyselect_ropt` process (`-t`). |
| `--nrkeep` | `32` | Number of stage-1 candidates (lowest `exp_E` across all windows) to root-optimize. `<= 0` keeps all. Match CADO-NFS's `tasks.polyselect.nrkeep` for the digit size when comparing (10 at c60, 20 at c70, 40 at c90). Those defaults assume CADO's stock `admax`; on a larger range scale it with the candidate count, or the optimum is likely to be cut (see [baseline.md](baseline.md#shortlist-experiment-same-sweep-larger-nrkeep)). |
| `--ropteffort` | (none) | Root-sieve effort for the shortlist (`-ropteffort`, float). CADO-NFS's parameter files use 0.1 (c60) to 0.2 (c90); the binary's own default is 5. |
| `--incr` | (none) | Leading-coefficient increment passed to `polyselect` (`-incr`). CADO-NFS's parameter files use 60; the binary's own default is also 60. |
| `--nq` | (none) | Number of special-q's per `ad` passed to `polyselect` (`-nq`). CADO-NFS's parameter files use 64 (c60, c70) or 256 (c90); the binary's own default is 1000. |
| `--area` | (none) | Sieving area passed to `polyselect_ropt` (`-area`) for the Murphy's E computation. Set it, together with `--Bf` / `--Bg`, to the values `cado-nfs.py` derives from its `tasks.I` / `tasks.lim*` parameters when comparing scores against a CADO-NFS run. |
| `--Bf` | (none) | Algebraic smoothness bound for Murphy's E (`-Bf` on `polyselect_ropt`). |
| `--Bg` | (none) | Rational smoothness bound for Murphy's E (`-Bg` on `polyselect_ropt`). |
| `--seed` | (none) | PRNG seed for the `random` strategy (reproducibility). |
| `--stage2-mode` | `standalone` | How stage-2 root-opt is invoked: `standalone`, `flag`, or `python`. |

### Examples

Grid sweep with 4-way parallelism, CADO-style shortlist of 16:

```bash
rsa42 run \
    -n 353493749731236273014678071260920590602836471602131 \
    --degree 4 -P 2000 \
    --admin 0 --admax 100000 --window 12500 \
    --strategy grid --budget 8 --concurrency 4 \
    --nrkeep 16 --ropteffort 0.2
```

Random search with a fixed seed:

```bash
rsa42 run \
    -n 353493749731236273014678071260920590602836471602131 \
    --degree 4 -P 2000 \
    --admin 0 --admax 200000 --window 25000 \
    --strategy random --budget 20 --concurrency 8 --seed 42
```

### Output

Each completed stage-1 job prints a one-line summary. `exp_E` is the stage-1
score (lower is better). The cost is given as wall clock followed by CPU
(core-seconds); with `--threads 8` the second number is the larger one, and it
is the one budgets are stated in:

```
[completed] a1b2c3d4 (12.3s / 95.1 core-s)  6 size-opt polys, best exp_E=14.43
[  timeout] e5f6a7b8 (600.0s)  stage-1 timed out after 600s
[   failed] 9a0b1c2d (0.4s / 0.4 core-s)  stage-1 exited with code 1
```

A killed run shows wall clock alone: the wrapper reports only after waiting on
the child, so a timed-out job's CPU is genuinely unknown rather than zero.

When the budget is spent, the shortlist is announced and each root-optimization
batch prints its own line, then the run totals its cost per stage:

```
Stage 1 done: 48 size-optimized polynomials; root-optimizing the best 16 by exp_E.
[completed] ropt-3f9a1c2b (41.0s / 321.9 core-s)  8 in -> 8 out, best MurphyE=7.487e-06
[completed] ropt-b71e0d44 (39.2s / 307.4 core-s)  8 in -> 8 out, best MurphyE=7.171e-06

Done: 8/8 jobs completed, 16 root-optimized polynomials scored.
Selection cost: stage 1 761.2 core-s, stage 2 629.3 core-s, total 1390.5 core-s
Best MurphyE this run: 7.487000e-06 (job a1b2c3d4)
```

The job id on the last line is the stage-1 window that produced the winning
polynomial, not the root-optimization batch.

If any run could not be accounted for, the cost line says so
(`[2 run(s) unaccounted]`) rather than quietly reporting a total that is too
low. That happens when runs timed out, or when no GNU `time` is installed --
see [CPU accounting](#cpu-accounting).

### CPU accounting

Every budget in [workplan.md](workplan.md) is denominated in CPU seconds, so the
harness records them per subprocess:

| Column | Source | Use |
|---|---|---|
| `duration_s` | Harness wall clock | What you wait for. Undercounts a `-t N` run by up to N. |
| `cpu_s` | Kernel rusage, via the GNU `time` wrapper | **The budget figure.** User + system seconds for that one child. |
| `cado_cpu_s` | CADO's own `# Stat: total phase took Xs` | Independent cross-check; the two should agree to within process start-up. |

`resource.getrusage(RUSAGE_CHILDREN)` is not used: it is process-wide and
cumulative, so with `--concurrency` subprocesses in flight it cannot attribute
CPU to a single job. The wrapper writes to a file inside the job's scratch dir,
never to stdout, so parsed output is byte-identical to an unwrapped run.

Without a GNU `time` on the machine (`/usr/bin/time`, package `time` on
Debian/Ubuntu) the harness still runs: it logs a warning once, leaves `cpu_s`
empty, and falls back to `cado_cpu_s` in the printed cost.

## `rsa42 best`

Query the database for the globally best polynomials.

```
rsa42 best [--limit N]
```

| Flag | Default | Description |
|------|---------|-------------|
| `--limit` | `10` | Number of rows to show. |

### Example

```
$ rsa42 best --limit 5
Top 5 polynomials by Murphy's E:
  1. MurphyE=7.487e-06  alpha=-4.850  stage=root  job=a1b2c3d4
  2. MurphyE=7.171e-06  alpha=-3.900  stage=root  job=e5f6a7b8
  ...
```

## `rsa42 suite`

Generate or verify a benchmark number suite. The suites are the fixed set of
composites every measurement in [workplan.md](workplan.md) is reported against,
so they are generated from committed seeds rather than picked ad hoc.

```
rsa42 suite [--out PATH] [--name NAME] [--digits D [D ...]] [--count N] [--seed SEED] [--force]
rsa42 suite --verify [--out PATH]
```

| Flag | Default | Description |
|------|---------|-------------|
| `--out` | `suites/calibration.json` | Suite file to write or verify. |
| `--verify` | off | Re-derive every number from its seed and check it, instead of generating. |
| `--name` | `calibration` | Suite name; also part of every member's seed. |
| `--digits` | `90 100 110 120 130 140` | Decimal sizes to generate. |
| `--count` | `3` | Numbers per size. |
| `--seed` | `rsa42/v1` | Master seed. Changing it changes every number in the suite. |
| `--force` | off | Allow replacing an existing suite that holds different numbers. |

### What the numbers are

Each member is a balanced semiprime with **exactly** the stated digit count.
Both factors are drawn from `[isqrt(10^(d-1)) + 1, isqrt(10^d))`, which forces
their product into `[10^(d-1), 10^d)` by construction — a c110 number is never
accidentally 109 digits. Factors land within a small ratio of each other, and a
pair closer than `4 * n^(1/4)` is rejected, since Fermat's method would factor
such an `n` outright and the benchmark would measure nothing.

The factors are committed next to `n`. They are not secret — the seed already
determines them — and publishing them lets anyone confirm a member is a genuine
semiprime without rerunning a primality test.

### Reproducibility

Randomness is a SHA-256 counter stream keyed by a readable per-number seed
(`rsa42/v1/calibration/c110/2`), not a language PRNG, so an independent
reimplementation in any language derives the same numbers. Nothing
non-deterministic (timestamp, hostname, unordered map) enters the file, and
`suites/*.json` is pinned to LF in `.gitattributes`, so regenerating a suite
reproduces its file byte for byte. That is asserted by a test, not just claimed.

Generating over an existing file is refused when the numbers differ — results
already reported against an id such as `c110-2` would stop being reproducible —
unless `--force` is given.

### Example

```
$ rsa42 suite
Wrote 18 numbers to suites/calibration.json (generator sha256-ctr/v1)
  c90: c90-0, c90-1, c90-2
  c100: c100-0, c100-1, c100-2
  ...
Reproduce with: rsa42 suite --verify --out suites/calibration.json

$ rsa42 suite --verify
OK: 18 numbers in 'calibration' reproduce from their seeds, and every factor
pair is prime (sha256-ctr/v1).
```
