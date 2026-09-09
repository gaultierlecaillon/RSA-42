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

Only c60 and c70 were run. c90 is listed so the same set can be reused.

### CADO-NFS side

`cado-nfs.py` was run on each number with the stock per-size parameter file
(`parameters/factor/params.c60`, `params.c70`) and `--server-threads 8`, with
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

"Same polynomial" means the harness's best row in SQLite and CADO's chosen
`<name>.poly` agree on every field: all `c0..c4`, `Y0`, `Y1`, and `skew`. The
c60 winner is `f = 1080x^4 + 4772076x^3 + ...`, `g = 23990893667x - 106059678934312`,
skew 3167.871; the c70 winner is `f = 20160x^4 + 513402624x^3 + ...`,
`g = 2189426734723x - 3405223414539454`, skew 6508.056.

The full top-10 / top-20 root-optimized lists also coincide value for value
(e.g. c60: 9.082e-06, 8.501e-06, 7.726e-06, 7.587e-06, 7.054e-06, ...).

CPU time reported by CADO for the binaries themselves: c60 size-opt 0.56 s,
root-opt 3.69 s; c70 size-opt 2.04 s, root-opt 7.49 s. The harness runs the
same binaries with the same argv, so its CPU cost is the same; the wall-clock
difference is driver overhead (see below).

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
~/bench/run_harness.sh 60     # harness at the argv captured from the CADO run
python3 ~/bench/compare.py 60 # coefficient-level comparison of the two winners
```

They are not part of the repository; the essential pieces are the parameter
mapping above and the `slaves.*` workaround.
