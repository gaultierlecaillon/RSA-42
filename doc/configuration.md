# Configuration

All configuration is environment-driven. There are zero hardcoded paths in the
codebase. Settings are loaded via `pydantic-settings` from either real
environment variables or a `.env` file in the project root.

## Variables

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `CADO_BIN_DIR` | `Path` | **(required — no default)** | Directory containing `polyselect` and `polyselect_ropt`. Has no default because CADO-NFS builds are host-specific; the harness refuses to run until it is set. |
| `DB_PATH` | `Path` | `$XDG_DATA_HOME/rsa42/rsa42.db` (`~/.local/share/rsa42/rsa42.db`) | SQLite database file for persisted jobs and results. |
| `WORK_DIR` | `Path` | `$XDG_DATA_HOME/rsa42/tmp` (`~/.local/share/rsa42/tmp`) | Root scratch directory. Each job gets its own subdirectory here; it is deleted on completion/timeout/kill. Never use `/tmp`. |
| `DEFAULT_TIMEOUT_S` | `float` | `600` | Default wall-clock timeout in seconds, applied separately to each stage-1 job and to each root-optimization batch. |

## How it works

The `Settings` class in `rsa42.config` reads from the environment at
construction time. The `.env` file is loaded automatically by `pydantic-settings`
if present. You can override any variable with a real env var:

```bash
# .env
CADO_BIN_DIR=/home/alice/opt/cado-nfs/build/myhost/polyselect
DB_PATH=/home/alice/rsa42/results.db
WORK_DIR=/home/alice/rsa-42/scratch
DEFAULT_TIMEOUT_S=1200
```

Or inline:

```bash
WORK_DIR=/tmp/test-run rsa42 run -n ...  # overrides .env
```

## Scratch management

Each stage-1 job creates `WORK_DIR/<job_id>/`, and each root-optimization batch
creates `WORK_DIR/ropt-<id>/` holding the shortlist's `candidates.poly`.
CADO-NFS intermediate files are written there too (via `TMPDIR`/`TMP`/`TEMP`
env vars). The directory is always removed in a `finally` block — a crash,
timeout, or kill cannot leak files.

The parent directories (`WORK_DIR` and `DB_PATH`'s parent) are created
automatically on startup.
