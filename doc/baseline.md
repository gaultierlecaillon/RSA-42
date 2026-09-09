# Baseline: RSA-42 vs `cado-nfs.py` at equal parameters

This page records a controlled comparison between the harness and CADO-NFS's
own driver (`cado-nfs.py`), run with the *same* binaries, the *same* numbers,
and the *same* polynomial-selection parameters. Its purpose is narrow: to show
that the orchestration layer reproduces CADO-NFS's polynomial selection exactly,
so that any future difference in results can be attributed to a *strategy*, not
to a plumbing bug.

## Setup

| Item | Value |
|------|-------|
| Date | 2026-09-09 |
| Host | WSL2 Ubuntu 26.04, 8 threads available to the run |
| CADO-NFS | commit `69ced0b19` (Sat Sep 5 2026), built under `~/opt/cado-nfs` |
| Harness | this repository at `1f04f0e` plus the `--incr/--nq/--area/--Bf/--Bg` flags (see [cli-reference.md](cli-reference.md)) |
| Numbers | seeded semiprimes `p * q` with `p`, `q` of equal digit length, generated from seed `42` |

Test numbers (seed 42):

```
c60 339433999686381843692453068502828999373150788722191806383411
c70 1832538410365229972021875157898517332336914810551950112902960468899111
c90 292839462532360574002253297116809449723229355432608172049616273485730425673930278762581117
```

All three sizes were run against `cado-nfs.py`. The c70 number is also used
for the strategy and shortlist experiments further down.

### CADO-NFS side

`cado-nfs.py` was run on each number with the stock per-size parameter file
(`parameters/factor/params.c60`, `params.c70`, `params.c90`) and `--server-threads 8`, with
`--screenlog COMMAND` so every command line it issued was captured. The driver
was killed as soon as it logged `Generate Factor Base: Starting`, i.e. the
moment polynomial selection finished.

The exact stage-1 / stage-2 command lines it issued (c60 shown; c70 is the
same shape with the c70 values):

```
polyselect -P 420 -N <N> -degree 4 -t 2 -admin 0    -admax 5000  -incr 60 -nq 64
polyselect -P 420 -N <N> -degree 4 -t 2 -admin 5000 -admax 10000 -incr 60 -nq 64
polyselect_ropt -t 2 -inputpolys <raw_0> -ropteffort 0.1 -area 32485408768.0 -Bf 524288.0 -Bg 262144.0
polyselect_ropt -t 2 -inputpolys <raw_6> -ropteffort 0.1 -area 32485408768.0 -Bf 524288.0 -Bg 262144.0
```

At c90 the shape is the same with 20 stage-1 workunits of 5000 (`admax 100000`),
`-nq 256`, `-ropteffort 0.2`, `-area 421366071296.0 -Bf 8388608.0 -Bg 8388608.0`,
and two extra stage-1 flags, `-v -sopteffort 0`, which are the binary's defaults
and do not change the search.

Two things are worth noting in that argv, because the harness had to be
extended to match them:

* Stage 1 receives `-incr 60 -nq 64`. `nq` is the number of special-q
  combinations per leading coefficient; the binary's default is 1000, so
  running without it is a ~15x larger search per window.
* Stage 2 receives `-area`, `-Bf`, `-Bg`. These are the sieving area and
  smoothness bounds over which Murphy's E is *evaluated*. CADO-NFS derives them
  from its per-size sieving parameters (`I`, `lim0`, `lim1`). Without them,
  `polyselect_ropt` scores against its defaults (`area=1e16`, `Bf=1e7`,
  `Bg=5e6`) and the resulting Murphy's E is on a different scale. The number is
  not wrong, but it is not comparable to a CADO-NFS run.

### Harness side

The harness was invoked with flags chosen so that every subprocess argv is
identical to CADO's:

```bash
# c60
rsa42 run -n 339433999686381843692453068502828999373150788722191806383411 \
    --degree 4 -P 420 --admin 0 --admax 10000 --window 5000 --incr 60 --nq 64 \
    --strategy grid --budget 2 --concurrency 4 --threads 2 \
    --nrkeep 10 --ropteffort 0.1 --area 32485408768.0 --Bf 524288.0 --Bg 262144.0

# c70
rsa42 run -n 1832538410365229972021875157898517332336914810551950112902960468899111 \
    --degree 4 -P 1800 --admin 0 --admax 44000 --window 22000 --incr 60 --nq 64 \
    --strategy grid --budget 2 --concurrency 4 --threads 2 \
    --nrkeep 20 --ropteffort 0.1 --area 39090913280.0 --Bf 2097152.0 --Bg 1048576.0

# c90
rsa42 run -n 292839462532360574002253297116809449723229355432608172049616273485730425673930278762581117 \
    --degree 4 -P 10000 --admin 0 --admax 100000 --window 5000 --incr 60 --nq 256 \
    --strategy grid --budget 20 --concurrency 4 --threads 2 \
    --nrkeep 40 --ropteffort 0.2 --area 421366071296.0 --Bf 8388608.0 --Bg 8388608.0
```

The mapping from CADO parameters to harness flags:

| `params.cNN` key | Harness flag |
|------------------|--------------|
| `tasks.polyselect.degree` | `--degree` |
| `tasks.polyselect.P` | `-P` |
| `tasks.polyselect.admin` / `admax` | `--admin` / `--admax` |
| `tasks.polyselect.adrange` | `--window` (one workunit == one window) |
| `tasks.polyselect.incr` | `--incr` |
| `tasks.polyselect.nq` | `--nq` |
| `tasks.polyselect.nrkeep` | `--nrkeep` |
| `tasks.polyselect.ropteffort` | `--ropteffort` |
| `tasks.polyselect.threads` (derived: `tasks.threads / 4`) | `--threads` |
| `-area/-Bf/-Bg` as logged in `<name>.wucmd` | `--area` / `--Bf` / `--Bg` |

`--area`, `--Bf` and `--Bg` are not in the parameter file; read them from the
`polyselect_ropt` line in `<workdir>/<name>.wucmd` after a CADO run, or from
the `# MurphyE (Bf=...,Bg=...,area=...)` comment in the final `.poly`.

## Results

| Size | Driver | Best Murphy's E | Same polynomial | Stage-1 candidates | Root-optimized | Wall (polyselect only) |
|------|--------|-----------------|-----------------|--------------------|----------------|------------------------|
| c60 | `cado-nfs.py` | 9.082e-06 | — | 75 | 10 | 7.6 s |
| c60 | `rsa42` | 9.082e-06 | yes | 75 | 10 | 1.5 s |
| c70 | `cado-nfs.py` | 1.378e-05 | — | 224 | 20 | 7.8 s |
| c70 | `rsa42` | 1.378e-05 | yes | 224 | 20 | 2.5 s |
| c90 | `cado-nfs.py` | 4.310e-06 | — | 1460 | 40 | 14.0 s |
| c90 | `rsa42` | 4.310e-06 | yes | 1460 | 40 | 8.7 s |

"Same polynomial" means the harness's best row in SQLite and CADO's chosen
`<name>.poly` agree on every field: all `c0..c4`, `Y0`, `Y1`, and `skew`. The
c60 winner is `f = 1080x^4 + 4772076x^3 + ...`, `g = 23990893667x - 106059678934312`,
skew 3167.871; the c70 winner is `f = 20160x^4 + 513402624x^3 + ...`,
`g = 2189426734723x - 3405223414539454`, skew 6508.056; the c90 winner is
`f = 900x^4 + 1451749377x^3 + ...`, `g = 13592810529086059x + 1502561370141574667313`,
skew 104317.563.

The full top-10 / top-20 root-optimized lists also coincide value for value
(e.g. c60: 9.082e-06, 8.501e-06, 7.726e-06, 7.587e-06, 7.054e-06, ...).

CPU time reported by CADO for the binaries themselves: c60 size-opt 0.56 s,
root-opt 3.69 s; c70 size-opt 2.04 s, root-opt 7.49 s; c90 size-opt 30.01 s,
root-opt 31.81 s. The harness runs the same binaries with the same argv, so its
CPU cost is the same; the wall-clock difference is driver overhead (server
start-up, HTTPS workunit hand-off, one-second polling), which is a fixed cost
and already shrinks from 5x at c60 to 1.6x at c90.

### How to read this

This is a correctness result, not a performance result. Identical output is
the *expected* outcome: both drivers run the same deterministic binaries over
the same `ad` ranges with the same shortlist cut. What it buys is attribution.
From here on, any difference between a harness run and a CADO run is a
strategy or parameter choice, not the runner, the parser, the shortlist, or
the attribution of results back to windows.

It says nothing about search strategy, because CADO's stock files exhaust the
whole `ad` range and the grid strategy tiles that same range. The next two
sections are the first experiments where the strategy has room to matter.

## Strategy experiment (c70, oversized range)

The c70 number, with the stage-1 / stage-2 parameters above, but with the
`ad` range widened to 10x what `params.c70` covers: `--admin 0 --admax 440000`,
`--window 22000` (20 windows). Each strategy gets `--budget 4`, i.e. 20 %
coverage. The 20-window exhaustive grid is run once as the reference. Every
run uses `--nrkeep 20` (the c70 default) and `--concurrency 4 --threads 2`.

| Run | Windows searched | Stage-1 candidates | Best Murphy's E | Window of the winner | Wall |
|-----|------------------|--------------------|-----------------|----------------------|------|
| `grid`, budget 20 (exhaustive) | all 20 | 2259 | 1.334e-05 | 0..22000 | 4.9 s |
| `grid`, budget 4 | 0..88000 | 456 | 1.334e-05 | 0..22000 | 2.4 s |
| `random`, seed 1 | 4 random | 431 | 1.445e-05 | 70445..92445 | 2.5 s |
| `random`, seed 2 | 4 random | 471 | 1.362e-05 | 29649..51649 | 2.2 s |
| `random`, seed 3 | 4 random | 446 | 1.496e-05 | 124761..146761 | 2.4 s |
| `random`, seed 4 | 4 random | 448 | 1.496e-05 | 123757..145757 | 2.4 s |
| `random`, seed 5 | 4 random | 430 | 1.496e-05 | 133926..155926 | 2.2 s |

Taken at face value this says random beats grid, and that the exhaustive
sweep is beaten by a 20 % sample of itself. That second statement cannot be a
strategy effect: the exhaustive run searched every window the random runs
searched, plus more. The only thing that differs is the ratio of shortlist
size to candidate count: 20 of 2259 for the exhaustive run versus 20 of about
450 for every budget-4 run. The follow-up below isolates that.

## Shortlist experiment (same sweep, larger `nrkeep`)

The exhaustive 20-window sweep from the previous section, rerun with the
shortlist cut relaxed. `--nrkeep 100` keeps the same 5-per-window ratio the
budget-4 runs had; `--nrkeep 0` root-optimizes every stage-1 candidate and
therefore gives the true optimum of the whole range at these parameters.

| `--nrkeep` | Root-optimized | Best Murphy's E | Window of the winner | Wall |
|------------|----------------|-----------------|----------------------|------|
| 20 | 20 | 1.334e-05 | 0..22000 | 4.9 s |
| 100 | 100 | 1.890e-05 | 0..22000 | 9.1 s |
| 0 (all) | 2259 | 1.890e-05 | 0..22000 | 135.1 s |

Per-window best after root optimization, `--nrkeep 0` (top ten of twenty):

```
      0..22000   1.890e-05
  44000..66000   1.830e-05
  66000..88000   1.724e-05
  88000..110000  1.644e-05
 374000..396000  1.622e-05
 308000..330000  1.612e-05
 220000..242000  1.560e-05
 176000..198000  1.542e-05
 154000..176000  1.522e-05
 132000..154000  1.496e-05
```

Rank by `exp_E` of each window's *best* stage-1 candidate, among all 2259:
window 0..22000 ranks 2nd, 44000..66000 ranks 1st, 66000..88000 ranks 75th,
88000..110000 ranks 15th, 374000..396000 ranks 185th. Stage-1 parents are not
recoverable per polynomial after root optimization (rotation changes the
coefficients), so the per-polynomial rank of the actual winner is not known.
What is known is that with `--nrkeep 20` the 0..22000 window yielded at most
1.334e-05, so the candidate that becomes 1.890e-05 is outside the global top
20 by `exp_E`, and inside the top 100.

### What this shows

* **`exp_E` is a weak predictor of post-root-sieve Murphy's E.** The global
  optimum over 2259 candidates was not in the top 20 by `exp_E`; the
  5th-best window's best candidate ranked 185th. A fixed `nrkeep` tuned for
  CADO's default range (224 candidates at c70) is far too tight once the
  candidate pool is 10x larger, and it cost 30 % of the achievable Murphy's E
  here (1.334e-05 vs 1.890e-05).
* **The random-strategy "wins" were a shortlist artifact.** Every random run
  root-optimized roughly 1 in 22 of its candidates; the exhaustive grid
  root-optimized 1 in 113. The three seeds that scored 1.496e-05 all sampled a
  window overlapping 132000..154000, whose true best is exactly 1.496e-05.
  They did not find a better polynomial than the grid; they root-optimized
  more of what they found. Once the cut is relaxed, the exhaustive grid wins
  by a wide margin, as it must.
* **`--nrkeep 100` recovered the optimum for 2x the wall time; `--nrkeep 0`
  cost 28x.** At c70 root optimization is about 0.06 s per candidate, so
  cutting is optional. At RSA sizes it is hours per batch, so the cut is
  mandatory and the question becomes how to rank candidates for it. That is
  the first real opening for a smarter strategy: not *which windows to
  search*, but *which stage-1 candidates deserve the root sieve*.

### Practical consequences

* Scale `--nrkeep` with the candidate pool, not with the digit size. A
  keep-ratio (top N % by `exp_E`) would be a better CLI knob than a count.
* Compare strategies only at equal keep-ratio, and report the exhaustive
  `--nrkeep 0` optimum alongside so results are stated as "fraction of the
  achievable optimum found per CPU-second", not as raw Murphy's E.
* The `random` vs `grid` question at 20 % coverage is still open. At equal
  keep-ratio (5 per window) the exhaustive grid's per-window bests span
  1.306e-05 to 1.890e-05, so a 4-window sample will land anywhere in that
  range depending on luck; several seeds and a larger budget are needed
  before either strategy can be called better.

## What was found along the way

* **`cado-nfs.py` with an explicit `--parameters` file launches no clients.**
  It only defaults `slaves.hostnames=localhost` when it picked the parameter
  file itself. With `--parameters`, the polyselect workunits are queued and
  never executed; the driver waits indefinitely. Pass
  `slaves.hostnames=localhost slaves.nrclients=<n>` on the command line
  (this is what the bench wrapper does).
* **The harness lacked `-incr`, `-nq`, `-area`, `-Bf`, `-Bg` at the CLI.**
  The job model already carried `incr` and `nq`, but no strategy set them and
  the CLI did not expose them. Stage 2 had no way to pass the Murphy's E
  evaluation parameters at all. All five are now CLI flags.

## Reproducing

On the WSL host used for this run, the scripts live under `~/bench/`:

```bash
~/bench/run_cado.sh 60 8      # cado-nfs.py baseline, 8 threads, stops after polyselect
~/bench/run_harness.sh 60     # harness at the argv captured from the CADO run's .wucmd
python3 ~/bench/compare.py 60 # coefficient-level comparison of the two winners
~/bench/strat_exp.sh          # c70 strategy experiment: full grid, grid budget 4, random x5 seeds
~/bench/strat_exp2.sh         # same sweep with --nrkeep 100 and --nrkeep 0
```

`run_harness.sh` takes the digit size only; it derives every flag from the
`<name>.wucmd` CADO wrote and from `params.c<NN>`, so it works for any size
`run_cado.sh` has been run for.

They are not part of the repository; the essential pieces are the parameter
mapping above and the `slaves.*` workaround.
