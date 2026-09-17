"""Unit tests for the SQLite persistence layer :mod:`rsa42.storage`."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from rsa42.config import Settings
from rsa42.models import JobStatus, PolyResult, PolySelectJob, RunOutcome
from rsa42.storage import Storage


def _settings(tmp_path: Path) -> Settings:
    os.environ["CADO_BIN_DIR"] = str(tmp_path)
    os.environ["DB_PATH"] = str(tmp_path / "rsa42.db")
    os.environ["WORK_DIR"] = str(tmp_path / "work")
    return Settings()


def _storage(tmp_path: Path) -> Storage:
    return Storage(_settings(tmp_path))


@pytest.fixture()
def storage(tmp_path: Path) -> Storage:
    return _storage(tmp_path)


def test_job_roundtrip_preserves_rsa_bignums(storage: Storage) -> None:
    job = PolySelectJob(
        job_id="j1",
        n="12345678901234567890123456789012345678901234567890123456",
        degree=6,
        p=2000,
        admin=0,
        admax=1_000_000,
        incr=60,
        nq=256,
        strategy="grid",
    )
    storage.save_job(job, status=JobStatus.PENDING)


def test_save_outcome_persists_results_with_bignums(storage: Storage) -> None:
    job = PolySelectJob(
        job_id="j2", n="12345678901234567890123", degree=4, p=2000, admin=0, admax=1
    )
    storage.save_job(job)
    result = PolyResult(
        job_id="j2",
        n="12345678901234567890123",
        coeffs=[-277565266791543881995216199713801103343120, 119315717514047],
        y0=-63730815674528809384182726872690294718557593795189,
        y1=1088490549904721147363535943642516549004615434629,
        skew=4194.30,
        murphy_e=1.23e-09,
        stage="root",
    )
    storage.save_outcome(
        RunOutcome(job_id="j2", status=JobStatus.COMPLETED, returncode=0, results=[result])
    )

    rows = storage.get_results("j2")
    assert len(rows) == 1
    got = rows[0]
    assert got.murphy_e == pytest.approx(1.23e-09)
    # Big integers survive the TEXT-column round trip exactly.
    assert got.y0 == -63730815674528809384182726872690294718557593795189
    assert got.y1 == 1088490549904721147363535943642516549004615434629
    assert got.coeffs == [-277565266791543881995216199713801103343120, 119315717514047]


def test_best_results_orders_by_murphy_e(storage: Storage) -> None:
    job = PolySelectJob(job_id="j3", n="1", degree=1, p=2, admin=0, admax=1)
    storage.save_job(job)
    for _i, me in enumerate([1.0e-9, 5.0e-6, 2.0e-7, 9.0e-8]):
        storage.save_result(
            PolyResult(job_id="j3", n="1", coeffs=[1, 1], murphy_e=me, stage="root")
        )
    best = storage.best_results(limit=10)
    assert [r.murphy_e for r in best] == [5.0e-6, 2.0e-7, 9.0e-8, 1.0e-9]


def test_best_results_respects_limit(storage: Storage) -> None:
    job = PolySelectJob(job_id="j4", n="1", degree=1, p=2, admin=0, admax=1)
    storage.save_job(job)
    from rsa42.models import PolyResult

    for i in range(5):
        storage.save_result(
            PolyResult(job_id="j4", n="1", coeffs=[1, 1], murphy_e=float(i + 1), stage="root")
        )
    assert len(storage.best_results(limit=2)) == 2


def test_init_schema_is_idempotent(tmp_path: Path) -> None:
    """Creating the Storage twice does not fail (CREATE TABLE IF NOT EXISTS)."""
    s1 = _storage(tmp_path)
    s2 = _storage(tmp_path)
    s1.init_db()
    s2.init_db()


def test_outcome_persists_both_cpu_figures(storage: Storage) -> None:
    """Both CPU columns round-trip, and neither collapses into the other.

    ``cpu_s`` is what budgets are enforced against and ``cado_cpu_s`` is the
    independent cross-check; storing one value for both would destroy the only
    signal that the wrapper and CADO disagree.
    """
    job = PolySelectJob(job_id="j5", n="1", degree=4, p=2000, admin=0, admax=1)
    storage.save_job(job)
    storage.save_outcome(
        RunOutcome(
            job_id="j5",
            status=JobStatus.COMPLETED,
            returncode=0,
            duration_s=3.5,
            cpu_s=54.25,
            cado_cpu_s=53.90,
        )
    )
    with storage._connect() as conn:
        row = conn.execute(
            "SELECT duration_s, cpu_s, cado_cpu_s FROM jobs WHERE job_id='j5'"
        ).fetchone()
    assert row["duration_s"] == pytest.approx(3.5)
    assert row["cpu_s"] == pytest.approx(54.25)
    assert row["cado_cpu_s"] == pytest.approx(53.90)


def test_cpu_columns_are_added_to_a_preexisting_database(tmp_path: Path) -> None:
    """A database created before the CPU columns existed is migrated on open.

    ``CREATE TABLE IF NOT EXISTS`` leaves an old ``jobs`` table untouched, so
    without the ALTER pass every write of ``cpu_s`` would fail on exactly the
    databases that hold the existing baseline runs.
    """
    import sqlite3

    db = tmp_path / "rsa42.db"
    legacy = sqlite3.connect(str(db))
    legacy.executescript(
        """
        CREATE TABLE jobs (
            job_id TEXT PRIMARY KEY, n TEXT NOT NULL, degree INTEGER NOT NULL,
            p INTEGER NOT NULL, admin INTEGER NOT NULL, admax INTEGER NOT NULL,
            incr INTEGER, nq INTEGER, threads INTEGER, timeout_s REAL,
            strategy TEXT, extra_args TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'pending', returncode INTEGER,
            duration_s REAL, error TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        """
    )
    legacy.commit()
    legacy.close()

    storage = _storage(tmp_path)  # opening runs init_db, and so the migration
    job = PolySelectJob(job_id="old", n="1", degree=4, p=2000, admin=0, admax=1)
    storage.save_job(job)
    storage.save_outcome(
        RunOutcome(job_id="old", status=JobStatus.COMPLETED, returncode=0, cpu_s=7.5)
    )
    with storage._connect() as conn:
        row = conn.execute("SELECT cpu_s, cado_cpu_s FROM jobs WHERE job_id='old'").fetchone()
    assert row["cpu_s"] == pytest.approx(7.5)
    assert row["cado_cpu_s"] is None
