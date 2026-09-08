# CLI Reference

The `rsa42` entry point is registered in `pyproject.toml` and exposes two
subcommands: `run` and `best`.

## `rsa42 run`

Drive a strategy through the two-stage polyselect pipeline.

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
| `--budget` | `8` | Max jobs to execute. Bounds unbounded strategies like `random`. |
| `--concurrency` | `4` | Max jobs running simultaneously. |
| `--threads` | (none) | Worker threads per polyselect invocation (`-t`). |
| `--ropteffort` | (none) | Stage-2 root-sieve effort (`-ropteffort`); higher = more thorough root-opt. |
| `--seed` | (none) | PRNG seed for the `random` strategy (reproducibility). |
| `--stage2-mode` | `standalone` | How stage-2 root-opt is invoked: `standalone`, `flag`, or `python`. |

### Examples

Grid sweep with 4-way parallelism:

```bash
rsa42 run \
    -n 353493749731236273014678071260920590602836471602131 \
    --degree 6 -P 2000 \
    --admin 0 --admax 100000 --window 12500 \
    --strategy grid --budget 8 --concurrency 4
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

Each completed job prints a one-line summary:

```
[ COMPLETED] a1b2c3d4 (12.3s)  MurphyE=7.487e-06
[  TIMEOUT] e5f6a7b8 (600.0s)  stage-1 timed out after 600s
[   FAILED] 9a0b1c2d (0.4s)   stage-1 exited with code 1
```

At the end of the run, a summary reports total completions and the best Murphy's E
found.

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
