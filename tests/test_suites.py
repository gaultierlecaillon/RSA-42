"""Unit tests for :mod:`rsa42.suites`.

The suites are the fixed ground the whole plan stands on: every measurement in
``doc/workplan.md`` is reported against a number id, so these tests care less
about the generator's internals than about two promises it makes to anyone
reading a result later --- that the committed numbers are what they claim to be,
and that the seeds regenerate them exactly.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rsa42.models import Suite
from rsa42.suites import (
    GENERATOR,
    generate_suite,
    is_probable_prime,
    load_suite,
    save_suite,
    semiprime,
    verify_suite,
)

CALIBRATION = Path(__file__).parent.parent / "suites" / "calibration.json"


# --- the committed suite -----------------------------------------------------


def test_committed_calibration_suite_verifies() -> None:
    """The suite in the repo is sound: primes, products, digits, seeds.

    This is the regression guard on the dataset itself. A change to the
    generator that silently altered the numbers would break every result already
    reported against these ids, and it fails here first.
    """
    suite = load_suite(CALIBRATION)
    assert verify_suite(suite) == []


def test_committed_suite_covers_the_planned_sizes() -> None:
    """P0-2 asks for three numbers each at c90 through c140."""
    suite = load_suite(CALIBRATION)
    by_size: dict[int, int] = {}
    for entry in suite.numbers:
        by_size[entry.digits] = by_size.get(entry.digits, 0) + 1
    assert by_size == {90: 3, 100: 3, 110: 3, 120: 3, 130: 3, 140: 3}


def test_committed_suite_regenerates_byte_for_byte(tmp_path: Path) -> None:
    """Regenerating from the committed master seed reproduces the file exactly.

    Nothing non-deterministic (a timestamp, a hostname, an unordered dict) may
    leak into the file, or the seed stops being a reproducibility claim.
    """
    committed = load_suite(CALIBRATION)
    sizes = sorted({e.digits for e in committed.numbers})
    count = len(committed.numbers) // len(sizes)

    regenerated = generate_suite(committed.name, sizes, count, committed.master_seed)
    out = tmp_path / "again.json"
    save_suite(regenerated, out)

    # Compared as bytes, not text: reading as text would undo a platform
    # newline difference and hide exactly the divergence this asserts against.
    assert out.read_bytes() == CALIBRATION.read_bytes()
    assert b"\r\n" not in out.read_bytes(), "suite files are LF on every platform"


# --- generation properties ---------------------------------------------------


@pytest.mark.parametrize("digits", [10, 21, 40, 90])
def test_semiprime_has_exactly_the_requested_digits(digits: int) -> None:
    """Both odd and even sizes land on the nose, by construction not by retry."""
    n, p, q = semiprime(digits, f"test/{digits}")
    assert len(str(n)) == digits
    assert p * q == n
    assert p < q
    assert is_probable_prime(p) and is_probable_prime(q)


def test_generation_is_deterministic_and_seed_sensitive() -> None:
    """The same seed always gives the same number; a different one does not."""
    assert semiprime(60, "seed-a") == semiprime(60, "seed-a")
    assert semiprime(60, "seed-a") != semiprime(60, "seed-b")


def test_factors_are_balanced_and_not_fermat_factorable() -> None:
    """A suite member must not be accidentally easy.

    Factors close to each other fall to Fermat's method in moments, which would
    make a "c130" benchmark measure nothing. The generator excludes that case
    rather than trusting the odds.
    """
    for i in range(8):
        n, p, q = semiprime(80, f"balance/{i}")
        assert q < 4 * p, "factors should stay within a small ratio"
        # Comfortably clear of the n^(1/4) threshold where Fermat succeeds.
        assert (q - p) ** 4 > n


def test_semiprime_rejects_sizes_with_no_room() -> None:
    """Below four digits the factor range cannot hold two distinct primes."""
    with pytest.raises(ValueError, match="digits must be >= 4"):
        semiprime(3, "x")


# --- primality test ----------------------------------------------------------


def test_is_probable_prime_on_known_values() -> None:
    """Small primes pass, and the usual liars do not."""
    for prime in (2, 3, 5, 7, 97, 7919, 1_000_003):
        assert is_probable_prime(prime), prime
    for composite in (0, 1, 4, 9, 91, 7917, 1_000_001):
        assert not is_probable_prime(composite), composite


def test_is_probable_prime_rejects_carmichael_numbers() -> None:
    """Carmichael numbers pass Fermat's test for every coprime base.

    They are the reason the test is Miller-Rabin rather than Fermat; a suite
    built on one would have a composite "prime" factor.
    """
    for carmichael in (561, 1105, 1729, 2465, 41041, 825265):
        assert not is_probable_prime(carmichael), carmichael


# --- serialization -----------------------------------------------------------


def test_suite_round_trips_through_disk(tmp_path: Path) -> None:
    """Saving and loading preserves every field, big integers included."""
    suite = generate_suite("tiny", [30], 2, "round-trip")
    path = tmp_path / "tiny.json"
    save_suite(suite, path)
    assert load_suite(path) == suite
    # Stored as decimal strings, so no integer ever passes through a JSON float.
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert all(isinstance(entry["n"], str) for entry in raw["numbers"])
    assert raw["generator"] == GENERATOR


def test_verify_reports_a_tampered_number() -> None:
    """A committed value that its seed does not reproduce is caught."""
    suite = generate_suite("tamper", [30], 1, "s")
    entry = suite.numbers[0]
    tampered = Suite(
        name=suite.name,
        generator=suite.generator,
        master_seed=suite.master_seed,
        numbers=[entry.model_copy(update={"n": str(int(entry.n) + 2)})],
    )
    problems = verify_suite(tampered)
    assert any("p * q != n" in p for p in problems)
    assert any("seed does not reproduce" in p for p in problems)
