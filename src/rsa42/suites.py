"""Deterministic generation of the benchmark number suites (workplan P0-2).

Every measurement in ``doc/workplan.md`` is a comparison against CADO-NFS on a
*fixed, public* set of numbers: the calibration suite here, then the train,
holdout and validation suites of P2-1. Those numbers therefore have to be
reproducible by anyone, from the committed seeds alone, on any machine and in
any language. That constraint drives every choice below:

* **Randomness is a hash stream, not a PRNG.** ``random.Random(seed)`` is
  Mersenne Twister, reproducible only under CPython's implementation. A
  SHA-256 counter stream (:func:`_draw`) is specified by the hash alone, so an
  independent reimplementation gets the same primes.
* **Nothing non-deterministic enters the file.** No timestamps, no hostnames,
  no insertion order that depends on scheduling — regenerating a suite from its
  seed must reproduce the file byte for byte, which is what ``--verify``
  checks.
* **The digit count is exact by construction, not by retry.** Drawing both
  factors from ``[isqrt(10^(d-1)) + 1, isqrt(10^d))`` forces their product into
  ``[10^(d-1), 10^d)``, so a c110 number is never accidentally 109 digits.

The numbers are balanced semiprimes, which is what makes size the only variable
that matters: both factors land within a factor of about 3.2 of each other, so
no suite member is accidentally easy for ECM or Fermat. Factors are committed
alongside ``n`` because they are *not* secret — the seed already determines
them — and publishing them lets anyone verify a suite member is a genuine
semiprime without rerunning a primality test.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterator
from pathlib import Path

from .models import Suite, SuiteNumber

# Product of the primes below 100. A candidate sharing a factor with this is
# composite, and one gcd rules out about 76 % of odd candidates far more cheaply
# than a Miller-Rabin round would.
_SMALL_PRIME_PRODUCT = math.prod(
    [
        2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47,
        53, 59, 61, 67, 71, 73, 79, 83, 89, 97,
    ]
)  # fmt: skip

# Miller-Rabin bases. The first 32 primes are the standard fixed set; composites
# passing all of them are unknown and would have to be constructed deliberately.
# Because the candidates here come from a public seed rather than an adversary,
# that is already conclusive — the seed-derived bases added in
# :func:`is_probable_prime` are belt-and-braces, and cost nothing.
_MR_FIXED_BASES = (
    2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53,
    59, 61, 67, 71, 73, 79, 83, 89, 97, 101, 103, 107, 109, 113, 127, 131,
)  # fmt: skip

# Extra modulo headroom when mapping a hash draw onto a range: with 64 bits more
# than the range needs, the bias from the modulo is below 2^-64 and a rejection
# loop (which would complicate reproducing this in another language) is not
# worth its cost.
_MODULO_HEADROOM_BITS = 64

# Identifies the algorithm that turns a seed into a number, so a future change
# to the stream is visible in the file rather than silently producing a
# different suite under the same seeds.
GENERATOR = "sha256-ctr/v1"


def _stream(seed: str) -> Iterator[int]:
    """Yield an endless deterministic sequence of 256-bit integers from a seed.

    Args:
        seed: Any string; the suite uses readable ones like ``c110/1``.

    Yields:
        ``int.from_bytes(sha256(f"{seed}/{counter}"))`` for counter = 0, 1, ...
    """
    counter = 0
    while True:
        digest = hashlib.sha256(f"{seed}/{counter}".encode()).digest()
        counter += 1
        yield int.from_bytes(digest, "big")


def _draw(stream: Iterator[int], lo: int, hi: int) -> int:
    """Draw an integer from ``[lo, hi)`` off a hash stream.

    Consumes as many 256-bit blocks as the range needs plus
    :data:`_MODULO_HEADROOM_BITS`, so the modulo bias is negligible.

    Args:
        stream: Source of 256-bit blocks.
        lo: Inclusive lower bound.
        hi: Exclusive upper bound, greater than ``lo``.

    Returns:
        An integer in ``[lo, hi)``.
    """
    span = hi - lo
    want_bits = span.bit_length() + _MODULO_HEADROOM_BITS
    value = 0
    for _ in range((want_bits + 255) // 256):
        value = (value << 256) | next(stream)
    return lo + value % span


def is_probable_prime(n: int, stream: Iterator[int] | None = None) -> bool:
    """Miller-Rabin primality test.

    Args:
        n: The integer to test.
        stream: Optional hash stream supplying 16 extra bases on top of
            :data:`_MR_FIXED_BASES`, keeping the test deterministic given the
            seed while not relying on a fixed base set alone.

    Returns:
        ``True`` if ``n`` is prime with overwhelming probability.
    """
    if n < 2:
        return False
    for small in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        if n % small == 0:
            return n == small
    # n - 1 == d * 2^r with d odd.
    r = 0
    d = n - 1
    while d % 2 == 0:
        d //= 2
        r += 1

    bases = list(_MR_FIXED_BASES)
    if stream is not None:
        bases += [_draw(stream, 2, n - 1) for _ in range(16)]

    for base in bases:
        a = base % n
        if a < 2:
            continue
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = x * x % n
            if x == n - 1:
                break
        else:
            return False
    return True


def _random_prime(stream: Iterator[int], lo: int, hi: int) -> int:
    """Draw a uniformly random prime from ``[lo, hi)``.

    Candidates are drawn independently rather than by stepping upward from one
    random start: sequential search biases towards primes that follow a long
    prime gap, and independent draws cost little once the gcd prefilter has
    discarded the easy composites.

    Args:
        stream: Source of deterministic randomness.
        lo: Inclusive lower bound.
        hi: Exclusive upper bound.

    Returns:
        A prime in ``[lo, hi)``.
    """
    while True:
        candidate = _draw(stream, lo, hi) | 1
        if candidate >= hi:
            continue
        if math.gcd(candidate, _SMALL_PRIME_PRODUCT) != 1:
            continue
        if is_probable_prime(candidate, stream):
            return candidate


def semiprime(digits: int, seed: str) -> tuple[int, int, int]:
    """Build one balanced semiprime with exactly ``digits`` decimal digits.

    Args:
        digits: Decimal length of the product.
        seed: Seed string; the same seed always yields the same number.

    Returns:
        Tuple ``(n, p, q)`` with ``p < q``, ``n == p * q``, and ``n`` having
        exactly ``digits`` digits.

    Raises:
        ValueError: If ``digits`` is below 4, where the factor range is too
            narrow to hold two distinct primes.
    """
    if digits < 4:
        raise ValueError(f"digits must be >= 4, got {digits}")

    # Both factors in [lo, hi) forces the product into [lo^2, hi^2), which is
    # contained in [10^(digits-1), 10^digits) by the choice of bounds.
    lo = math.isqrt(10 ** (digits - 1)) + 1
    hi = math.isqrt(10**digits)

    stream = _stream(seed)
    while True:
        p = _random_prime(stream, lo, hi)
        q = _random_prime(stream, lo, hi)
        if p == q:
            continue
        p, q = min(p, q), max(p, q)
        n = p * q
        # Fermat's method factors N quickly when |p - q| is around N^(1/4) or
        # less. Random draws make that vanishingly unlikely, but a suite member
        # that fell into it would be trivially factorable and silently useless
        # as a benchmark, so it is excluded rather than hoped against.
        if q - p <= 4 * math.isqrt(math.isqrt(n)):
            continue
        return n, p, q


def generate_suite(
    name: str,
    digit_sizes: list[int],
    count: int,
    master_seed: str,
) -> Suite:
    """Generate a full suite of numbers, deterministically.

    Args:
        name: Suite name, recorded in the file and used in every seed.
        digit_sizes: Decimal sizes to generate, e.g. ``[90, 100, 110]``.
        count: Numbers per size.
        master_seed: Root seed string; changing it changes every number.

    Returns:
        The populated :class:`~rsa42.models.Suite`.
    """
    numbers: list[SuiteNumber] = []
    for digits in digit_sizes:
        for index in range(count):
            # The per-number seed is readable and self-describing, so a single
            # suite member can be reproduced without replaying the whole suite.
            seed = f"{master_seed}/{name}/c{digits}/{index}"
            n, p, q = semiprime(digits, seed)
            numbers.append(
                SuiteNumber(
                    id=f"c{digits}-{index}",
                    digits=digits,
                    seed=seed,
                    n=str(n),
                    p=str(p),
                    q=str(q),
                )
            )
    return Suite(name=name, generator=GENERATOR, master_seed=master_seed, numbers=numbers)


def verify_suite(suite: Suite) -> list[str]:
    """Re-derive every number from its seed and check the committed values.

    This is the guarantee the whole plan leans on: that a result reported
    against ``c110-2`` can be reproduced by someone who has only this file.

    Args:
        suite: The loaded suite.

    Returns:
        A list of human-readable problems; empty means the suite is sound.
    """
    problems: list[str] = []
    for entry in suite.numbers:
        n, p, q = int(entry.n), int(entry.p), int(entry.q)
        if p * q != n:
            problems.append(f"{entry.id}: p * q != n")
        if len(entry.n) != entry.digits:
            problems.append(f"{entry.id}: declared {entry.digits} digits, has {len(entry.n)}")
        if not is_probable_prime(p):
            problems.append(f"{entry.id}: p is not prime")
        if not is_probable_prime(q):
            problems.append(f"{entry.id}: q is not prime")
        # The seed is the reproducibility claim; check it actually holds.
        again = semiprime(entry.digits, entry.seed)
        if again != (n, p, q):
            problems.append(f"{entry.id}: seed does not reproduce the committed number")
    return problems


def save_suite(suite: Suite, path: Path) -> None:
    """Write a suite as stable, diff-friendly JSON.

    Args:
        suite: The suite to write.
        path: Destination file; parent directories are created.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = suite.model_dump()
    # newline="" defeats the platform newline translation. Without it Windows
    # writes CRLF and Linux LF, so the same seed would produce two files that
    # differ on disk and the byte-for-byte reproducibility claim would be false.
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="")


def load_suite(path: Path) -> Suite:
    """Read a suite from disk.

    Args:
        path: The JSON file written by :func:`save_suite`.

    Returns:
        The parsed :class:`~rsa42.models.Suite`.
    """
    return Suite.model_validate_json(path.read_text(encoding="utf-8"))
