# Setup

## Prerequisites

- **Linux** (developed on WSL2 Ubuntu 26.04; not tested on macOS/Windows)
- **Python >= 3.11**
- **CADO-NFS** built from source (see [Building CADO-NFS](#building-cado-nfs))
- **System packages** (one-time `sudo` install):

```bash
sudo apt update && sudo apt install -y build-essential cmake \
     libgmp-dev libmpfr-dev libmpc-dev zlib1g-dev python3-pip python3-venv
```

## Building CADO-NFS

```bash
git clone https://gitlab.inria.fr/cado-nfs/cado-nfs.git ~/opt/cado-nfs
cd ~/opt/cado-nfs
git checkout 69ced0b19          # pinned ref — do NOT track master
make -j$(nproc)                  # ~10-20 min on 16 cores
```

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

Edit `.env` to point at your CADO-NFS build and preferred paths:

| Variable | Description | Default |
|----------|-------------|---------|
| `CADO_BIN_DIR` | Directory containing `polyselect` and `polyselect_ropt`. | `~/opt/cado-nfs/build/<hostname>/polyselect` |
| `DB_PATH` | SQLite database file for persisted results. | `~/rsa-42/rsa42.db` |
| `WORK_DIR` | Per-run scratch directory (never `/tmp`). | `~/rsa-42/tmp` |
| `DEFAULT_TIMEOUT_S` | Per-stage wall-clock timeout in seconds. | `600` |

## Verify

```bash
pytest                    # all tests should pass
ruff check src/ tests/    # lint clean
mypy src/rsa42/           # type clean
```
