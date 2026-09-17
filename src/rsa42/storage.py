"""SQLite persistence layer for jobs and parsed polynomial results.

This module is the only place that touches the database. It maps the pydantic
models (:mod:`rsa42.models`) to and from a small relational schema and keeps all
SQL localized so the rest of the harness stays storage-agnostic. It uses the
stdlib :mod:`sqlite3` driver (no third-party dependency, per PLAN.md).

Design notes:
    * Connections are short-lived and created per public call; SQLite handles
      concurrent readers well and the harness writes are low-frequency, so a
      connection pool would be premature. ``check_same_thread=False`` is *not*
      used — callers on other threads open their own :class:`Storage`.
    * The schema is created idempotently via ``CREATE TABLE IF NOT EXISTS`` so
      the first run bootstraps the database with no separate migration step.
      Columns added later cannot be picked up that way, so :data:`_ADDED_COLUMNS`
      carries them and :meth:`Storage._add_missing_columns` ``ALTER``s them in on
      open — additive only, never a destructive rewrite.
    * Coefficient lists and the free-form ``extra_args`` map are stored as JSON
      text columns; RSA-sized ``N`` and the big-integer ``Y0``/``Y1`` are stored
      as TEXT to avoid SQLite's 64-bit integer ceiling.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .config import Settings, get_settings
from .models import JobStatus, PolyResult, PolySelectJob, RunOutcome

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id        TEXT PRIMARY KEY,
    n             TEXT NOT NULL,
    degree        INTEGER NOT NULL,
    p             INTEGER NOT NULL,
    admin         INTEGER NOT NULL,
    admax         INTEGER NOT NULL,
    incr          INTEGER,
    nq            INTEGER,
    threads       INTEGER,
    timeout_s     REAL,
    strategy      TEXT,
    extra_args    TEXT NOT NULL DEFAULT '{}',
    status        TEXT NOT NULL DEFAULT 'pending',
    returncode    INTEGER,
    duration_s    REAL,
    cpu_s         REAL,
    cado_cpu_s    REAL,
    error         TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS results (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id        TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
    n             TEXT NOT NULL,
    coeffs        TEXT NOT NULL DEFAULT '[]',
    y0            TEXT,
    y1            TEXT,
    skew          REAL,
    lognorm       REAL,
    alpha         REAL,
    exp_e         REAL,
    e             REAL,
    murphy_e      REAL,
    stage         TEXT,
    raw           TEXT,
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_results_job ON results(job_id);
CREATE INDEX IF NOT EXISTS idx_results_murphy ON results(murphy_e);
"""

# Columns introduced after the initial schema. ``CREATE TABLE IF NOT EXISTS``
# silently leaves an existing table alone, so a database created before a column
# landed needs an explicit ``ALTER``. Appending here (never rewriting _SCHEMA's
# history) keeps fresh and pre-existing databases on the same shape.
_ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("jobs", "cpu_s", "REAL"),
    ("jobs", "cado_cpu_s", "REAL"),
)


class Storage:
    """Thin SQLite-backed persistence for jobs and results.

    Args:
        settings: Resolved :class:`~rsa42.config.Settings`. When omitted, a fresh
            instance is loaded from the environment. Only ``db_path`` is used.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.db_path: Path = self.settings.db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    # --- connection helpers -------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        """Open a configured connection with foreign keys and row access by name."""
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def init_db(self) -> None:
        """Create the schema and apply additive migrations (idempotent)."""
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            self._add_missing_columns(conn)

    @staticmethod
    def _add_missing_columns(conn: sqlite3.Connection) -> None:
        """Add any :data:`_ADDED_COLUMNS` a pre-existing database is missing.

        Args:
            conn: Open connection, inside the caller's transaction.
        """
        for table, column, decl in _ADDED_COLUMNS:
            rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
            if column not in {row["name"] for row in rows}:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")

    # --- writes -------------------------------------------------------------

    def save_job(self, job: PolySelectJob, status: JobStatus = JobStatus.PENDING) -> None:
        """Insert or replace a job row.

        Args:
            job: The job to persist.
            status: Initial lifecycle status to record.
        """
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, n, degree, p, admin, admax, incr, nq,
                    threads, timeout_s, strategy, extra_args, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    n=excluded.n, degree=excluded.degree, p=excluded.p,
                    admin=excluded.admin, admax=excluded.admax,
                    incr=excluded.incr, nq=excluded.nq, threads=excluded.threads,
                    timeout_s=excluded.timeout_s, strategy=excluded.strategy,
                    extra_args=excluded.extra_args, status=excluded.status
                """,
                (
                    job.job_id,
                    job.n,
                    job.degree,
                    job.p,
                    job.admin,
                    job.admax,
                    job.incr,
                    job.nq,
                    job.threads,
                    job.timeout_s,
                    job.strategy,
                    json.dumps(job.extra_args),
                    status.value,
                ),
            )

    def save_outcome(self, outcome: RunOutcome) -> None:
        """Persist a run outcome: update the job row and insert its results.

        The job's terminal status, return code, wall-clock duration, both CPU
        figures, and error are written back onto the ``jobs`` row, and every
        parsed :class:`PolyResult` is appended to the ``results`` table in a
        single transaction. ``cpu_s`` is the column budgets are enforced
        against; ``cado_cpu_s`` is kept beside it as an independent cross-check
        rather than being collapsed into one "best available" number.

        Args:
            outcome: The terminal outcome produced by the runner.
        """
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE jobs
                   SET status=?, returncode=?, duration_s=?, cpu_s=?,
                       cado_cpu_s=?, error=?
                 WHERE job_id=?
                """,
                (
                    outcome.status.value,
                    outcome.returncode,
                    outcome.duration_s,
                    outcome.cpu_s,
                    outcome.cado_cpu_s,
                    outcome.error,
                    outcome.job_id,
                ),
            )
            for result in outcome.results:
                self._insert_result(conn, result)

    def save_result(self, result: PolyResult) -> None:
        """Insert a single parsed polynomial result.

        Args:
            result: The parsed result to persist.
        """
        with self._connect() as conn:
            self._insert_result(conn, result)

    def save_results(self, results: list[PolyResult]) -> None:
        """Insert several parsed results in one transaction.

        Used for root-optimized results, which belong to a batch spanning many
        jobs: each result's ``job_id`` must already name an existing job row
        (the runner attributes them to their originating stage-1 job).

        Args:
            results: The parsed results to persist.
        """
        if not results:
            return
        with self._connect() as conn:
            for result in results:
                self._insert_result(conn, result)

    @staticmethod
    def _insert_result(conn: sqlite3.Connection, result: PolyResult) -> None:
        """Insert one :class:`PolyResult` row using an open connection."""
        conn.execute(
            """
            INSERT INTO results (
                job_id, n, coeffs, y0, y1, skew, lognorm, alpha, exp_e, e,
                murphy_e, stage, raw, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                result.job_id,
                result.n,
                json.dumps(result.coeffs),
                str(result.y0) if result.y0 is not None else None,
                str(result.y1) if result.y1 is not None else None,
                result.skew,
                result.lognorm,
                result.alpha,
                result.exp_e,
                result.e,
                result.murphy_e,
                result.stage,
                result.raw,
                result.created_at.isoformat(),
            ),
        )

    # --- reads --------------------------------------------------------------

    def get_results(self, job_id: str) -> list[PolyResult]:
        """Return all results for a job, most recently created first.

        Args:
            job_id: Job whose results to fetch.

        Returns:
            A list of :class:`PolyResult` (possibly empty).
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM results WHERE job_id=? ORDER BY created_at DESC",
                (job_id,),
            ).fetchall()
        return [self._row_to_result(row) for row in rows]

    def best_results(self, limit: int = 10) -> list[PolyResult]:
        """Return the globally best polynomials by Murphy's E, descending.

        Args:
            limit: Maximum number of rows to return.

        Returns:
            Up to ``limit`` :class:`PolyResult` with a non-null Murphy's E,
            ordered from best (highest) to worst.
        """
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM results
                 WHERE murphy_e IS NOT NULL
                 ORDER BY murphy_e DESC
                 LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [self._row_to_result(row) for row in rows]

    @staticmethod
    def _row_to_result(row: sqlite3.Row) -> PolyResult:
        """Reconstruct a :class:`PolyResult` from a database row."""
        return PolyResult(
            job_id=row["job_id"],
            n=row["n"],
            coeffs=json.loads(row["coeffs"]),
            y0=int(row["y0"]) if row["y0"] is not None else None,
            y1=int(row["y1"]) if row["y1"] is not None else None,
            skew=row["skew"],
            lognorm=row["lognorm"],
            alpha=row["alpha"],
            exp_e=row["exp_e"],
            e=row["e"],
            murphy_e=row["murphy_e"],
            stage=row["stage"],
            raw=row["raw"],
            created_at=row["created_at"],
        )
