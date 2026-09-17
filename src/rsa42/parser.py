"""Pure extraction layer: raw CADO-NFS output -> :class:`PolyResult`.

This module is intentionally free of any process/execution concerns. It takes
text (the captured stdout of a ``polyselect`` / ``polyselect_ropt`` run) and
returns structured :class:`~rsa42.models.PolyResult` objects. Keeping parsing
pure makes it trivially unit-testable against fixtures and keeps the runner
decoupled from the (version-sensitive) output format.

Format (validated in PLAN.md Phase 1 against the pinned CADO-NFS build
``69ced0b19``; fixtures under ``tests/fixtures/`` are REAL captured output).

Only **uncommented** ``n:`` blocks are genuine results. Everything a leading
``#`` marks is informational and is skipped:

* Stage-1 (``polyselect``) prints, per candidate, a commented ``# Raw
  polynomial:`` block followed by an *uncommented* ``Size-optimized
  polynomial:`` block. Only the latter is a result::

      n: 3534937497...
      Y0: -1183964953582
      Y1: 521265463
      c0: -436755491733
      ...
      c4: 180
      # exp_E 14.45, lognorm 17.61, skew 610.22, 2 rroots

  Note: stage-1 has no standalone ``skew:`` line (skew lives in the comment)
  and reports ``exp_E`` — there is no ``alpha`` or ``MurphyE`` yet.

* Stage-2 (``polyselect_ropt``) prints commented ``### input polynomial N ###``
  blocks (skipped) and *uncommented* ``### root-optimized polynomial N ###``
  blocks (results)::

      n: 3534937497...
      Y0: -643674628567
      ...
      c4: 240
      skew: 1762.759
      # side 1 lognorm 20.33, E 15.32, alpha -5.01 (proj -1.21), 2 real roots
      # side 1 MurphyE(Bf=1.000e+07,Bg=5.000e+06,area=1.000e+16)=6.114e-06

  Here ``skew:`` IS a standalone line, and ``MurphyE`` (the optimization
  target) and ``alpha`` appear. A block ends before the trailing
  ``### Best MurphyE so far ...`` marker so that "best-so-far" running maxima
  are never mistaken for the block's own MurphyE.
"""

from __future__ import annotations

import logging
import re

from .models import PolyResult

_log = logging.getLogger(__name__)

# --- Field patterns (anchored; only match *uncommented* lines) --------------
# A leading '#' can never satisfy ``^\s*<key>`` because ``\s`` excludes '#',
# so these naturally ignore commented-out Raw/input polynomial blocks.

_RE_N = re.compile(r"^\s*n:\s*(\d+)\s*$", re.MULTILINE)
_RE_COEFF = re.compile(r"^\s*c(\d+):\s*(-?\d+)\s*$", re.MULTILINE)
_RE_Y0 = re.compile(r"^\s*Y0:\s*(-?\d+)\s*$", re.MULTILINE)
_RE_Y1 = re.compile(r"^\s*Y1:\s*(-?\d+)\s*$", re.MULTILINE)
# Standalone skew line (stage-2 root-optimized blocks).
_RE_SKEW_LINE = re.compile(r"^\s*skew:\s*([-+]?[\d.]+(?:[eE][-+]?\d+)?)", re.MULTILINE)

# --- Comment-line metrics (order-independent, searched within a block) ------

_FLOAT = r"([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)"
_RE_LOGNORM = re.compile(r"lognorm\s+" + _FLOAT)
# Skew inside the stage-1 comment line: "..., skew 610.22, 2 rroots".
_RE_SKEW_COMMENT = re.compile(r"skew\s+" + _FLOAT)
# Stage-1 expected-E metric: "exp_E 14.45".
_RE_EXP_E = re.compile(r"exp_E\s+" + _FLOAT)
# Stage-2 alpha: "alpha -5.01 (proj -1.21)" — capture the first value.
_RE_ALPHA = re.compile(r"alpha\s+" + _FLOAT)
# Stage-2 bare "E 15.32" — not preceded by a letter or underscore, so neither
# "exp_E" nor "MurphyE" is matched here.
_RE_E = re.compile(r"(?<![A-Za-z_])E\s+" + _FLOAT)
# MurphyE, e.g. "MurphyE(Bf=...,area=1.000e+16)=6.114e-06".
_RE_MURPHY = re.compile(r"MurphyE\s*(?:\([^)]*\))?\s*[=:]?\s*" + _FLOAT)
# Stage-2 block header carrying the input position, e.g.
# "### root-optimized polynomial 3 ###" (also matches "### input polynomial 3 ###",
# but those precede commented blocks and are superseded before any result).
_RE_HEADER_INDEX = re.compile(r"^\s*###.*?\bpolynomial\s+(\d+)\s*###", re.IGNORECASE)
# CADO-NFS's own CPU accounting, printed by both ``polyselect`` and
# ``polyselect_ropt`` on a clean exit: "# Stat: total phase took 2.48s". It is
# process CPU time (``seconds()`` in utils/timing.cpp reads
# CLOCK_PROCESS_CPUTIME_ID, i.e. all threads). The sibling line
# "# Stat: total phase took (WCT) 0.01s" is wall-clock and must NOT match, which
# the ``took\s+<number>`` shape guarantees.
_RE_CADO_CPU = re.compile(
    r"^\s*#\s*Stat:\s*total phase took\s+" + _FLOAT + r"s\s*$", re.MULTILINE
)


def parse_cado_cpu_s(text: str) -> float | None:
    """Extract CADO-NFS's self-reported CPU seconds from raw stage output.

    Args:
        text: Captured stdout of a ``polyselect`` / ``polyselect_ropt`` run.

    Returns:
        The value of the ``# Stat: total phase took Xs`` line, or ``None`` when
        the line is absent (killed / crashed run, or a format change).
    """
    match = _RE_CADO_CPU.search(text)
    return _to_float(match.group(1)) if match else None


def _to_float(value: str | None) -> float | None:
    """Convert a matched numeric string to float, or ``None`` if absent."""
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _is_block_start(line: str) -> bool:
    """Return True if ``line`` is an uncommented ``n:`` line (a block start)."""
    return _RE_N.match(line) is not None


def _is_block_end(line: str) -> bool:
    """Return True if ``line`` terminates the current block.

    A block is delimited by a blank line, a ``###`` marker (e.g. the
    ``### Best MurphyE so far`` running-maximum line, or the next
    ``### ... polynomial`` header), or the start of another block.
    """
    stripped = line.strip()
    if stripped == "":
        return True
    if stripped.startswith("###"):
        return True
    return _is_block_start(line)


def _split_blocks_indexed(text: str) -> list[tuple[int | None, str]]:
    """Split raw output into uncommented candidate-polynomial blocks.

    Each block begins at an uncommented ``n:`` line and extends through the
    following coefficient and metric lines, stopping *before* the first blank
    line, ``###`` marker, or subsequent block start. This deliberately excludes
    the commented ``# Raw polynomial:`` / ``### input polynomial`` blocks and the
    trailing ``### Best MurphyE so far`` running-maximum lines, so a block's
    metrics are unambiguously its own.

    Stage-2 output precedes each result with a ``### root-optimized polynomial
    K ###`` header; ``K`` (the input polynomial's position) is captured from
    the most recent such header and returned alongside the block. Stage-1
    output has no headers, so its index is ``None``.

    Args:
        text: Raw captured stdout.

    Returns:
        A list of ``(index, block_text)`` pairs, one per polynomial.
    """
    lines = text.splitlines()
    blocks: list[tuple[int | None, str]] = []
    pending_index: int | None = None
    i = 0
    n = len(lines)
    while i < n:
        if _is_block_start(lines[i]):
            block = [lines[i]]
            j = i + 1
            while j < n and not _is_block_end(lines[j]):
                block.append(lines[j])
                j += 1
            blocks.append((pending_index, "\n".join(block)))
            pending_index = None
            i = j
        else:
            header = _RE_HEADER_INDEX.match(lines[i])
            if header is not None:
                pending_index = int(header.group(1))
            i += 1
    return blocks


def _split_blocks(text: str) -> list[str]:
    """Return only the block texts from :func:`_split_blocks_indexed`."""
    return [block for _, block in _split_blocks_indexed(text)]


def _parse_block(
    block: str,
    job_id: str,
    stage: str | None,
    index: int | None = None,
) -> PolyResult | None:
    """Parse a single block into a :class:`PolyResult`.

    Args:
        block: Text of one uncommented candidate-polynomial block.
        job_id: Owning job identifier, stamped onto the result.
        stage: Pipeline stage label ("size" or "root"), if known.
        index: Input position from the stage-2 block header, if any.

    Returns:
        A populated :class:`PolyResult`, or ``None`` if the block contains no
        recognizable coefficients (and is therefore not a polynomial).
    """
    coeff_matches = _RE_COEFF.findall(block)
    if not coeff_matches:
        return None

    # Build a dense coefficient list indexed by power (c0..cN).
    by_power = {int(idx): int(val) for idx, val in coeff_matches}
    max_power = max(by_power)
    coeffs = [by_power.get(p, 0) for p in range(max_power + 1)]

    n_match = _RE_N.search(block)
    y0_match = _RE_Y0.search(block)
    y1_match = _RE_Y1.search(block)
    lognorm_match = _RE_LOGNORM.search(block)
    exp_e_match = _RE_EXP_E.search(block)
    alpha_match = _RE_ALPHA.search(block)
    e_match = _RE_E.search(block)
    murphy_match = _RE_MURPHY.search(block)

    # Skew: prefer the standalone `skew:` line (stage-2); fall back to the value
    # embedded in the stage-1 comment ("..., skew 610.22, ...").
    skew_match = _RE_SKEW_LINE.search(block) or _RE_SKEW_COMMENT.search(block)

    result = PolyResult(
        job_id=job_id,
        n=n_match.group(1) if n_match else "",
        coeffs=coeffs,
        y0=int(y0_match.group(1)) if y0_match else None,
        y1=int(y1_match.group(1)) if y1_match else None,
        skew=_to_float(skew_match.group(1)) if skew_match else None,
        lognorm=_to_float(lognorm_match.group(1)) if lognorm_match else None,
        exp_e=_to_float(exp_e_match.group(1)) if exp_e_match else None,
        alpha=_to_float(alpha_match.group(1)) if alpha_match else None,
        e=_to_float(e_match.group(1)) if e_match else None,
        murphy_e=_to_float(murphy_match.group(1)) if murphy_match else None,
        stage=stage,
        index=index,
        raw=block.strip(),
    )

    # Robustness net (see design.md "Why not pin CADO-NFS?"): the coefficient /
    # `.poly` fields are effectively frozen, but the scoring metrics live in
    # human-readable comment lines that can drift across CADO-NFS versions. A
    # drifted metric line silently yields None for every score, so a job looks
    # like it "succeeded" while producing nothing usable. If a block has real
    # coefficients but we extracted *none* of the comment-line metrics, that is
    # the visible symptom of such a format change -- surface it loudly rather
    # than dropping the data on the floor.
    metric_values = (
        result.lognorm,
        result.exp_e,
        result.alpha,
        result.e,
        result.murphy_e,
    )
    if all(value is None for value in metric_values):
        _log.warning(
            "parsed a polynomial (job %s, stage %s) with coefficients but no "
            "scoring metrics (lognorm/exp_E/alpha/E/MurphyE). This usually means "
            "the CADO-NFS metric-line output format has changed; the parser "
            "regexes in parser.py may need updating.",
            job_id,
            stage or "?",
        )

    return result


def parse_output(
    text: str,
    job_id: str,
    stage: str | None = None,
) -> list[PolyResult]:
    """Parse raw CADO-NFS stage output into structured results.

    Args:
        text: Captured stdout from a ``polyselect`` or ``polyselect_ropt``
            invocation.
        job_id: Identifier of the job that produced this output.
        stage: Optional stage label ("size" or "root") stamped onto results.

    Returns:
        A list of :class:`PolyResult`, one per uncommented polynomial block.
        May be empty if the output contains no polynomials.
    """
    results: list[PolyResult] = []
    for index, block in _split_blocks_indexed(text):
        parsed = _parse_block(block, job_id=job_id, stage=stage, index=index)
        if parsed is not None:
            results.append(parsed)
    return results


def format_poly(result: PolyResult) -> str:
    """Render a polynomial in the CADO-NFS ``.poly`` interchange format.

    Emits the frozen fields only (``n:``, ``Y0:``, ``Y1:``, ``c0..cN:``), which
    is exactly the uncommented content ``polyselect`` prints and
    ``polyselect_ropt -inputpolys`` reads back (verified in Phase 1: stage-1
    stdout is accepted directly). ``skew`` is deliberately omitted because
    stage-1 output has no ``skew:`` line and ``polyselect_ropt`` recomputes it.

    Args:
        result: The polynomial to render.

    Returns:
        The block text, without a trailing newline.
    """
    lines = [f"n: {result.n}"]
    if result.y0 is not None:
        lines.append(f"Y0: {result.y0}")
    if result.y1 is not None:
        lines.append(f"Y1: {result.y1}")
    lines.extend(f"c{power}: {coeff}" for power, coeff in enumerate(result.coeffs))
    return "\n".join(lines)


def format_polys(results: list[PolyResult]) -> str:
    """Render several polynomials as one ``-inputpolys`` file.

    Blocks are separated by a blank line, mirroring raw ``polyselect`` stdout,
    and their order defines the ``K`` in ``### root-optimized polynomial K ###``.

    Args:
        results: Polynomials to render, in the order they should be numbered.

    Returns:
        The full file contents, newline-terminated.
    """
    return "\n\n".join(format_poly(r) for r in results) + "\n"


def shortlist_by_exp_e(
    results: list[PolyResult], keep: int | float, total_candidates: int = 0
) -> list[PolyResult]:
    """Select the best size-optimized candidates for root optimization.

    Mirrors CADO-NFS's ``nrkeep``: across *all* stage-1 windows, keep the
    ``keep`` polynomials with the **lowest** ``exp_E`` (expected E after root
    optimization, ``lognorm + estimated alpha``; smaller is better) and spend
    root-sieve effort only on those. Duplicate polynomials (same coefficients
    and linear polynomial) are collapsed.

    Args:
        results: Candidate results from any number of jobs; entries without an
            ``exp_e`` or coefficients are ignored.
        keep: Maximum number to return. ``<= 0`` means keep all.
              If ``total_candidates > 0`` and ``keep > 0`` and ``keep < 1``,
              treated as a ratio: ``keep = max(1, int(total_candidates * keep))``.
        total_candidates: Total number of size-optimized candidates available
            across all windows. Defaults to 0; when > 0 and keep is a ratio
            (0 < keep < 1), the ratio is applied. When 0, keep is treated as
            an absolute count (backward-compatible).

    Returns:
        Up to ``keep`` results ordered from best (lowest ``exp_e``) to worst.
    """
    scored = [r for r in results if r.exp_e is not None and r.coeffs]
    scored.sort(key=lambda r: r.exp_e if r.exp_e is not None else float("inf"))
    seen: set[tuple[tuple[int, ...], int | None, int | None]] = set()
    chosen: list[PolyResult] = []
    for result in scored:
        key = (tuple(result.coeffs), result.y0, result.y1)
        if key in seen:
            continue
        seen.add(key)
        chosen.append(result)
        use_ratio = total_candidates > 0 and isinstance(keep, float) and 0 < keep < 1
        limit: int
        if use_ratio:
            limit = max(1, int(total_candidates * keep))
        elif keep > 0:
            limit = int(keep)
        else:
            limit = 1_000_000_000  # effectively infinity for comparison purposes
        if len(chosen) >= limit:
            break
    return chosen


def best_result(results: list[PolyResult]) -> PolyResult | None:
    """Return the result with the highest Murphy's E, or ``None`` if unscored.

    Args:
        results: Candidate results to compare.

    Returns:
        The :class:`PolyResult` maximizing ``murphy_e``, or ``None`` when no
        result carries a Murphy's E value.
    """
    scored = [r for r in results if r.murphy_e is not None]
    if not scored:
        return None
    return max(scored, key=lambda r: r.murphy_e if r.murphy_e is not None else 0.0)
