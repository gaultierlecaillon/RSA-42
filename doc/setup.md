# Setup

## Prerequisites

- **Linux** (developed on WSL2 Ubuntu 26.04; not tested on macOS/Windows)
- **Python >= 3.11**
- **CADO-NFS** built from source (see [Building CADO-NFS](#building-cado-nfs))
- **System packages** (one-time `sudo` install):

```bash
sudo apt update && sudo apt install -y build-essential cmake \
     libgmp-dev libmpfr-dev libmpc-dev zlib1g-dev python3-pip python3-venv time
```

`time` above is the GNU `/usr/bin/time` binary, not the shell builtin. The
harness uses it to charge each subprocess its CPU seconds, which is the unit
every budget is stated in. Without it runs still work, but `cpu_s` stays empty
and costs fall back to CADO's self-reported figure -- see
[CPU accounting](cli-reference.md#cpu-accounting).

## Building CADO-NFS

```bash
git clone https://gitlab.inria.fr/cado-nfs/cado-nfs.git ~/opt/cado-nfs
cd ~/opt/cado-nfs
make -j$(nproc)                  # ~10-20 min on 16 cores
```

No specific CADO-NFS ref is required: builds across a wide range of commits emit
a compatible `polyselect` output format. If a future build ever changes the
scoring-metric log lines, the parser tests under `tests/fixtures/` will flag it
and the harness warns at runtime (see [Design](design.md)).

After the build, the binaries live under `build/<hostname>/polyselect/`:

```
build/<hostname>/polyselect/
├── polyselect              # stage-1 (size optimization)
└── polyselect_ropt         # stage-2 (root optimization)
```

The hostname is machine-specific. Find yours with `hostname`.

## Python Environment

```bash
cd rsa-42
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
```

## Configuration

```bash
cp .env.example .env
```

Edit `.env` to point at your CADO-NFS build. Only `CADO_BIN_DIR` is required;
the rest have sensible defaults:

| Variable | Description | Default |
|----------|-------------|---------|
| `CADO_BIN_DIR` | Directory containing `polyselect` and `polyselect_ropt`. | **(required — no default)** |
| `DB_PATH` | SQLite database file for persisted results. | `~/.local/share/rsa42/rsa42.db` |
| `WORK_DIR` | Per-run scratch directory (never `/tmp`). | `~/.local/share/rsa42/tmp` |
| `DEFAULT_TIMEOUT_S` | Per-stage wall-clock timeout in seconds. | `600` |

`CADO_BIN_DIR` has no default because CADO-NFS builds are host-specific. If it is
unset or wrong, `rsa42 run` fails fast with an actionable message rather than
letting every job die on an opaque subprocess error.

## Verify

```bash
pytest                    # all tests should pass
ruff check src/ tests/    # lint clean
mypy src/rsa42/           # type clean
```
