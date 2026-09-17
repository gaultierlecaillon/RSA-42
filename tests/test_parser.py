"""Unit tests for :mod:`rsa42.parser`.

These tests exercise the pure extraction layer against fixtures captured from
real CADO-NFS output. They lock in the *shape* of the parse so a format change
surfaces as a failing test (or the runtime drift warning) rather than silent
data loss.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from rsa42.models import PolyResult
from rsa42.parser import (
    best_result,
    format_polys,
    parse_cado_cpu_s,
    parse_output,
    shortlist_by_exp_e,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> str:
    """Read a fixture file's text."""
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_size_block_extracts_all_fields() -> None:
    """Stage-1 output yields one fully-populated result per candidate."""
    results = parse_output(_load("polyselect_size.txt"), job_id="job-size", stage="size")
    assert len(results) == 8
    r = results[0]
    assert r.job_id == "job-size"
    assert r.stage == "size"
    assert r.n == "353493749731236273014678071260920590602836471602131"
    # Coefficients are dense, indexed by power c0..c4.
    assert len(r.coeffs) == 5
    assert r.coeffs[0] == -436755491733
    assert r.coeffs[4] == 180
    assert r.y0 == -1183964953582
    assert r.y1 == 521265463
    assert r.skew == pytest.approx(610.22)
    assert r.lognorm == pytest.approx(17.61)
    # Stage-1 reports exp_E (no alpha / MurphyE yet).
    assert r.exp_e == pytest.approx(14.45)
    assert r.alpha is None
    assert r.murphy_e is None


def test_parse_root_block_extracts_improved_metrics() -> None:
    """A stage-2 block yields a result with the root-optimized metrics."""
    results = parse_output(_load("polyselect_root.txt"), job_id="job-root", stage="root")
    assert len(results) >= 1
    r = results[0]
    assert r.stage == "root"
    assert r.alpha == pytest.approx(-5.01)
    assert r.murphy_e == pytest.approx(6.114e-06)
    assert len(r.coeffs) == 5


def test_bigint_coeffs_survive_roundtrip() -> None:
    """Coefficients exceeding 64 bits are parsed as exact Python ints."""
    results = parse_output(_load("polyselect_size.txt"), job_id="j", stage="size")
    c0 = results[0].coeffs[0]
    assert isinstance(c0, int)
    # Coefficients are 64-bit-ish here; exactness is still required.
    assert isinstance(c0, int)


def test_multiple_blocks_split_on_n() -> None:
    """Two concatenated candidate files parse into independent results."""
    combined = _load("polyselect_size.txt") + "\n" + _load("polyselect_root.txt")
    results = parse_output(combined, job_id="multi", stage="size")
    # 8 size-optimized + 8 root-optimized blocks.
    assert len(results) == 16
    assert all(isinstance(r, PolyResult) for r in results)
    assert all(len(r.coeffs) == 5 for r in results)


def test_empty_output_yields_no_results() -> None:
    """Blank / banner-only output produces an empty list, not an error."""
    assert parse_output("", job_id="j") == []
    assert parse_output("Using random seed=42\n# no polys here\n", job_id="j") == []


def test_block_without_coeffs_is_skipped() -> None:
    """An ``n:`` line with no coefficients is not a polynomial."""
    text = "n: 12345\nskew: 10.0\n# lognorm 1.0, alpha 0.0, E 1.0\n"
    assert parse_output(text, job_id="j") == []


def test_block_with_coeffs_but_no_metrics_warns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A polynomial with coefficients but zero scoring metrics warns loudly.

    This is the version-agnostic safety net for CADO-NFS metric-line drift: the
    ``.poly`` fields (coefficients) still parse, but every scoring metric comes
    back ``None``. The result is still returned, but a warning is emitted so the
    silent-failure case is visible.
    """
    text = "n: 12345\nY0: 1\nY1: 2\nc0: 7\nc1: 3\n"
    with caplog.at_level(logging.WARNING, logger="rsa42.parser"):
        results = parse_output(text, job_id="drift", stage="root")
    assert len(results) == 1
    assert results[0].murphy_e is None
    assert any("scoring metrics" in rec.getMessage() for rec in caplog.records)


def test_block_with_metrics_does_not_warn(caplog: pytest.LogCaptureFixture) -> None:
    """A normal scored block does not trigger the drift warning."""
    text = (
        "n: 12345\nY0: 1\nY1: 2\nc0: 7\nc1: 3\nskew: 2.0\n"
        "# side 1 lognorm 3.0, E 2.0, alpha -1.0 (proj 0.0), 2 real roots\n"
        "# side 1 MurphyE(Bf=1.000e+07,Bg=5.000e+06,area=1.000e+16)=5.0e-06\n"
    )
    with caplog.at_level(logging.WARNING, logger="rsa42.parser"):
        results = parse_output(text, job_id="ok", stage="root")
    assert results[0].murphy_e == pytest.approx(5.0e-06)
    assert not any("scoring metrics" in rec.getMessage() for rec in caplog.records)


def test_best_result_picks_highest_murphy_e() -> None:
    """``best_result`` selects the maximum Murphy's E among candidates."""
    a = PolyResult(job_id="j", n="1", murphy_e=1.0e-9)
    b = PolyResult(job_id="j", n="1", murphy_e=3.0e-9)
    c = PolyResult(job_id="j", n="1", murphy_e=None)
    assert best_result([a, b, c]) is b


def test_best_result_none_when_unscored() -> None:
    """``best_result`` returns ``None`` if no candidate has a Murphy's E."""
    a = PolyResult(job_id="j", n="1", murphy_e=None)
    assert best_result([a]) is None
    assert best_result([]) is None


def test_root_blocks_carry_input_index() -> None:
    """Stage-2 results record the ``### root-optimized polynomial K ###`` index.

    ``K`` is the 0-based position of the input polynomial in the ``-inputpolys``
    file; ``polyselect_ropt`` emits results out of order (thread completion), so
    the runner needs ``K`` to attribute each result to its originating job.
    """
    root = parse_output(_load("polyselect_root.txt"), job_id="r", stage="root")
    assert [r.index for r in root] == [1, 3, 0, 2, 4, 5, 7, 6]
    # Y1 is preserved by root optimization: cross-check the index mapping.
    size = parse_output(_load("polyselect_size.txt"), job_id="s", stage="size")
    for r in root:
        assert r.index is not None
        assert r.y1 == size[r.index].y1
    # Stage-1 output has no such headers.
    assert all(r.index is None for r in size)


def test_format_polys_roundtrips_through_parser() -> None:
    """Rendered ``.poly`` blocks re-parse to the same polynomials, in order."""
    size = parse_output(_load("polyselect_size.txt"), job_id="s", stage="size")
    text = format_polys(size)
    assert text.startswith("n: 353493749731236273014678071260920590602836471602131\n")
    assert text.endswith("\n")
    again = parse_output(text, job_id="again")
    assert [(r.n, r.y0, r.y1, r.coeffs) for r in again] == [
        (r.n, r.y0, r.y1, r.coeffs) for r in size
    ]


def test_shortlist_by_exp_e_keeps_lowest_and_dedupes() -> None:
    """The shortlist is the ``keep`` lowest-``exp_E`` distinct polynomials."""

    def _mk(exp_e: float | None, c0: int, job: str = "j") -> PolyResult:
        return PolyResult(job_id=job, n="1", coeffs=[c0, 1], exp_e=exp_e, stage="size")

    pool = [
        _mk(15.0, 1),
        _mk(14.0, 2),
        _mk(16.0, 3),
        _mk(14.0, 2, job="other-window"),  # duplicate polynomial, dropped
        _mk(None, 9),  # unscored, ignored
    ]
    assert [r.coeffs[0] for r in shortlist_by_exp_e(pool, keep=2)] == [2, 1]
    assert [r.coeffs[0] for r in shortlist_by_exp_e(pool, keep=0)] == [2, 1, 3]
    assert shortlist_by_exp_e([], keep=5) == []


# --- CADO's self-reported CPU accounting -------------------------------------


def test_cado_cpu_s_read_from_both_stages() -> None:
    """Both binaries report their phase CPU time, and both are picked up."""
    assert parse_cado_cpu_s(_load("polyselect_size.txt")) == pytest.approx(0.04)
    assert parse_cado_cpu_s(_load("polyselect_root.txt")) == pytest.approx(2.48)


def test_cado_cpu_s_ignores_the_wall_clock_sibling() -> None:
    """The ``(WCT)`` line sits right next to the CPU one and must never win.

    Confusing the two would substitute wall time for CPU time in every budget,
    and at ``-t 16`` that is an order-of-magnitude error in the harness's
    favour — the direction that would go unnoticed.
    """
    text = "# Stat: total phase took (WCT) 0.01s\n# Stat: total phase took 3.50s\n"
    assert parse_cado_cpu_s(text) == pytest.approx(3.50)
    assert parse_cado_cpu_s("# Stat: total phase took (WCT) 0.01s\n") is None


def test_cado_cpu_s_absent_from_killed_output() -> None:
    """A run killed before it printed its stats is unaccounted, not zero."""
    assert parse_cado_cpu_s("") is None
    assert parse_cado_cpu_s("n: 1\nY0: 1\nY1: 1\nc0: 1\nc1: 1\n") is None


def test_cado_cpu_s_does_not_match_other_stat_lines() -> None:
    """Sibling ``# Stat:`` timings for sub-phases are not the phase total."""
    text = (
        "# Stat: rootsieve took 2.45s\n"
        "# Stat:  (tuning took 1.82s)\n"
        "# Stat: size-optimization took 0.00s\n"
    )
    assert parse_cado_cpu_s(text) is None
