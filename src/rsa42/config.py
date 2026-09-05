"""Environment-driven configuration for the RSA-42 harness.

All paths and tunables are sourced from the environment (or a ``.env`` file)
via ``pydantic-settings``. There are intentionally zero hardcoded absolute
paths in the code base: everything the runtime needs to locate on disk is
expressed here and overridable through the environment.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, populated from env vars / ``.env``.

    Attributes:
        cado_bin_dir: Directory containing the built CADO-NFS binaries
            (``polyselect`` and the stage-2 root-optimization tool). The exact
            binary names/invocation form are resolved in :mod:`rsa42.runner`
            based on the Phase 1 build inspection.
        db_path: Path to the SQLite database file used for persistence.
        work_dir: Root directory for per-run scratch space. Each job gets its
            own subdirectory here; ``runner.py`` forces CADO-NFS intermediate
            files into this tree rather than the system ``/tmp``.
        default_timeout_s: Default wall-clock timeout (seconds) for a single
            polyselect stage before the subprocess is killed.
    """

    model_config = SettingsConfigDict(
        env_prefix="",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    cado_bin_dir: Path = Field(
        default=Path("/home/gaultier/opt/cado-nfs/build/DESKTOP-95F6297/polyselect"),
        alias="CADO_BIN_DIR",
        description=(
            "Directory holding the built CADO-NFS polyselect binaries. Phase 1 "
            "confirmed CADO-NFS emits no unified 'bin/' dir; the binaries live "
            "under build/<hostname>/polyselect/ (host-specific). Override via "
            "CADO_BIN_DIR for a different host/build."
        ),
    )
    db_path: Path = Field(
        default=Path("/home/gaultier/rsa-42/rsa42.db"),
        alias="DB_PATH",
        description="SQLite database file path.",
    )
    work_dir: Path = Field(
        default=Path("/home/gaultier/rsa-42/tmp"),
        alias="WORK_DIR",
        description="Root scratch directory for per-run temp files.",
    )
    default_timeout_s: float = Field(
        default=600.0,
        alias="DEFAULT_TIMEOUT_S",
        description="Default per-stage subprocess timeout in seconds.",
    )

    def ensure_dirs(self) -> None:
        """Create the work and DB parent directories if they do not exist."""
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    """Return a freshly loaded :class:`Settings` instance."""
    return Settings()
