"""Environment-driven configuration for the RSA-42 harness.

All paths and tunables are sourced from the environment (or a ``.env`` file)
via ``pydantic-settings``. There are intentionally zero hardcoded absolute
paths in the code base: everything the runtime needs to locate on disk is
expressed here and overridable through the environment.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigError(RuntimeError):
    """Raised when the runtime environment is misconfigured.

    Carries an actionable, human-readable message (what to set and where) so the
    CLI can surface it directly to the user instead of a raw stack trace.
    """


def _data_home() -> Path:
    """Return the base directory for the harness's own data (DB + scratch).

    Derived from the environment at call time so there are **no personal or
    machine-specific absolute paths baked into the source**. Honors
    ``$XDG_DATA_HOME`` when set, otherwise falls back to ``~/.local/share``.
    """
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "rsa42"


class Settings(BaseSettings):
    """Runtime configuration, populated from env vars / ``.env``.

    Attributes:
        cado_bin_dir: **Required.** Directory containing the built CADO-NFS
            binaries (``polyselect`` and the stage-2 root-optimization tool).
            Has no default because CADO-NFS builds are host-specific; the harness
            refuses to run until it is set (validated by :meth:`preflight`). The
            exact binary names/invocation form are resolved in :mod:`rsa42.runner`
            based on the Phase 1 build inspection.
        db_path: Path to the SQLite database file used for persistence. Defaults
            to ``$XDG_DATA_HOME/rsa42/rsa42.db`` (``~/.local/share/rsa42/...``).
        work_dir: Root directory for per-run scratch space. Each job gets its
            own subdirectory here; ``runner.py`` forces CADO-NFS intermediate
            files into this tree rather than the system ``/tmp``. Defaults to
            ``$XDG_DATA_HOME/rsa42/tmp``.
        default_timeout_s: Default wall-clock timeout (seconds) for a single
            polyselect stage before the subprocess is killed.
    """

    model_config = SettingsConfigDict(
        env_prefix="",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    cado_bin_dir: Path | None = Field(
        default=None,
        alias="CADO_BIN_DIR",
        description=(
            "REQUIRED. Directory holding the built CADO-NFS polyselect binaries "
            "(`polyselect` and `polyselect_ropt`). CADO-NFS builds are "
            "host-specific: the binaries live under build/<hostname>/polyselect/ "
            "in the CADO-NFS source tree. There is no default -- the harness "
            "refuses to run until this is set (see .env.example)."
        ),
    )
    db_path: Path = Field(
        default_factory=lambda: _data_home() / "rsa42.db",
        alias="DB_PATH",
        description="SQLite database file path (default: ~/.local/share/rsa42/rsa42.db).",
    )
    work_dir: Path = Field(
        default_factory=lambda: _data_home() / "tmp",
        alias="WORK_DIR",
        description=(
            "Root scratch directory for per-run temp files, never the system "
            "/tmp (default: ~/.local/share/rsa42/tmp)."
        ),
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

    def resolved_bin_dir(self) -> Path:
        """Return ``cado_bin_dir`` as a concrete path or raise :class:`ConfigError`.

        This is the single place that enforces the "``CADO_BIN_DIR`` is required"
        contract. It converts the ``None`` default (no config supplied) into an
        actionable error rather than letting a bogus path surface later as an
        opaque per-job ``FileNotFoundError`` from the subprocess spawn.

        Returns:
            The configured CADO-NFS binary directory.

        Raises:
            ConfigError: If ``CADO_BIN_DIR`` was never set.
        """
        if self.cado_bin_dir is None:
            raise ConfigError(
                "CADO_BIN_DIR is not set. Copy .env.example to .env and point "
                "CADO_BIN_DIR at your CADO-NFS build's polyselect directory, e.g.\n"
                "  CADO_BIN_DIR=<cado-nfs>/build/$(hostname)/polyselect\n"
                "(or export it as an environment variable)."
            )
        return self.cado_bin_dir

    def preflight(self, *, stage_binaries: tuple[str, ...] = ("polyselect",)) -> None:
        """Validate the runtime environment before any job is launched.

        Fails fast and loudly on a misconfigured environment so the user gets a
        single, clear message up front instead of every job failing opaquely.
        Checks, in order:

        * ``CADO_BIN_DIR`` is set (delegated to :meth:`resolved_bin_dir`),
        * it names an existing directory,
        * each expected stage binary exists there and is executable.

        Args:
            stage_binaries: Binary basenames that must be present and executable
                in ``cado_bin_dir`` (e.g. ``polyselect`` and, depending on the
                stage-2 mode, ``polyselect_ropt``).

        Raises:
            ConfigError: On the first failed check, with an actionable message.
        """
        bin_dir = self.resolved_bin_dir()
        if not bin_dir.exists():
            raise ConfigError(
                f"CADO_BIN_DIR does not exist: {bin_dir}\n"
                "Point it at your CADO-NFS build's polyselect directory "
                "(build/<hostname>/polyselect/ in the CADO-NFS source tree)."
            )
        if not bin_dir.is_dir():
            raise ConfigError(f"CADO_BIN_DIR is not a directory: {bin_dir}")
        for name in stage_binaries:
            binary = bin_dir / name
            if not binary.exists():
                raise ConfigError(
                    f"Required CADO-NFS binary {name!r} not found in {bin_dir}.\n"
                    "Has CADO-NFS been built? Expected it under "
                    "build/<hostname>/polyselect/."
                )
            if not os.access(binary, os.X_OK):
                raise ConfigError(f"CADO-NFS binary is not executable: {binary}")


def get_settings() -> Settings:
    """Return a freshly loaded :class:`Settings` instance."""
    return Settings()
