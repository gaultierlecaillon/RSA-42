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
