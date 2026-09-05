"""Unit tests for :mod:`rsa42.parser`.

These tests exercise the pure extraction layer against fixtures seeded from
CADO-NFS's documented polynomial output format. Per PLAN.md Phase 1 the fixtures
(and therefore these expected values) must be re-derived from REAL captured
output of the pinned CADO-NFS build; until then they lock in the *shape* of the
parse so a format change surfaces as a failing test rather than silent data loss.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from rsa42.models import PolyResult
from rsa42.parser import best_result, parse_output

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> str:
    """Read a fixture file's text."""
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_size_block_extracts_all_fields() -> None:
    """A stage-1 block yields one fully-populated result."""
    results = parse_output(_load("polyselect_size.txt"), job_id="job-size", stage="size")
    assert len(results) == 1
    r = results[0]
    assert r.job_id == "job-size"
    assert r.stage == "size"
    assert r.n == "90377629292003121684002147101760858109247336549001090677693440577"
    # Coefficients are dense, indexed by power c0..c6.
    assert len(r.coeffs) == 7
    assert r.coeffs[0] == -277565266791543881995216199713801103343120
    assert r.coeffs[6] == 119315717514047
    assert r.y0 == -63730815674528809384182726872690294718557593795189
    assert r.y1 == 1088490549904721147363535943642516549004615434629
    assert r.skew == pytest.approx(4194.30)
    assert r.lognorm == pytest.approx(61.36)
    assert r.alpha == pytest.approx(-7.23)
    assert r.murphy_e == pytest.approx(1.23e-09)


def test_parse_root_block_extracts_improved_metrics() -> None:
    """A stage-2 block yields a result with the root-optimized metrics."""
    results = parse_output(_load("polyselect_root.txt"), job_id="job-root", stage="root")
    assert len(results) == 1
    r = results[0]
    assert r.stage == "root"
    assert r.alpha == pytest.approx(-9.87)
    assert r.murphy_e == pytest.approx(3.87e-09)
    assert len(r.coeffs) == 7


def test_bigint_coeffs_survive_roundtrip() -> None:
    """Coefficients exceeding 64 bits are parsed as exact Python ints."""
    results = parse_output(_load("polyselect_size.txt"), job_id="j", stage="size")
    c0 = results[0].coeffs[0]
    assert isinstance(c0, int)
    # Value is far beyond a signed 64-bit range; exactness must be preserved.
    assert abs(c0) > 2**63


def test_multiple_blocks_split_on_n() -> None:
    """Two concatenated candidate blocks parse into two results."""
    combined = _load("polyselect_size.txt") + "\n" + _load("polyselect_root.txt")
    results = parse_output(combined, job_id="multi", stage="size")
    assert len(results) == 2
    assert all(isinstance(r, PolyResult) for r in results)
    assert all(len(r.coeffs) == 7 for r in results)


def test_empty_output_yields_no_results() -> None:
    """Blank / banner-only output produces an empty list, not an error."""
    assert parse_output("", job_id="j") == []
    assert parse_output("Using random seed=42\n# no polys here\n", job_id="j") == []


def test_block_without_coeffs_is_skipped() -> None:
    """An ``n:`` line with no coefficients is not a polynomial."""
    text = "n: 12345\nskew: 10.0\n# lognorm 1.0, alpha 0.0, E 1.0\n"
    assert parse_output(text, job_id="j") == []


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
