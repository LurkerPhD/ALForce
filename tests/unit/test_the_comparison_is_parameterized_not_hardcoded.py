"""The comparison primitives, with the corpus's rules passed IN.

Three copies of this exist today — ``nastran95-benchmark/scripts/benchmark.py``,
``mystran-benchmark/scripts/benchmark_mystran.py`` and
``scripts_v2/util/f2c_diff.py`` (whose docstring says it is "aligned with
benchmark.py", which is how a copy announces itself).  The first two differ
only in their volatile-line lists; the algorithm is character-identical.

So the algorithm moves here and the two things that are actually the corpus's
— the volatile-line patterns and the tolerance — become parameters.  That is
the whole difference between the old mechanism and this one: not a better
comparator, but a comparator that does not carry a corpus's numbers inside it.

What is pinned here is the SEMANTICS the three copies agree on, because a
comparison that quietly loosens is the one way this whole mechanism can go
wrong in a way nobody notices.
"""

from __future__ import annotations

from scripts_v2.edd.compare import lockstep, normalize, numclose

#: The SHAPE both golden-file corpora ship: platform and timing noise.  These
#: are regex sources because that is what the corpora declare — NASTRAN's list
#: includes ``^\d``, "a line starting with a digit is not compared".
_VOLATILE = (r'/ 95 X86_64', r'^\s*DATE:', r'^\s*END TIME:',
             r'^\s*TOTAL WALL CLOCK TIME', r'^\s*Total CPU time\s*=')


def test_normalize_drops_the_declared_volatile_lines():
    text = ('  PAGE 1\n'
            '  DATE: 09/22/26\n'
            '  DISPLACEMENT 1.0 2.0\n'
            '  Total CPU time = 3.191s\n')
    kept = normalize(text, drop=_VOLATILE)

    assert kept == [' PAGE 1', ' DISPLACEMENT 1.0 2.0']


def test_normalize_collapses_runs_of_whitespace_but_keeps_the_leading_one():
    """The corpora's own collapse is ``re.sub(r'\\s+', ' ', s)`` with no strip.

    Pinned because adding a ``.strip()`` looks like a tidy-up and is a
    loosening: a line that lost its indentation would stop differing from one
    that kept it.
    """
    kept = normalize('  A     1.0       2.0\n', drop=())
    assert kept == [' A 1.0 2.0']


def test_a_declared_pattern_is_matched_as_a_REGEX():
    """The corpus declares patterns, not literal text.

    NASTRAN's list contains ``^\\s*R\\s*=\\s*\\d+`` — "a line that is an R=
    assignment".  Matched as literal text it drops nothing at all, while
    looking entirely reasonable; matched as a regex it drops the line the
    corpus meant.

    The anchor also means column 0 for ``^``, which is why a corpus can use
    ``^\\d`` for a run-id header without losing its indented data rows.
    """
    text = '  R  = 3\n1234567\n  1.0 2.0\n'

    assert normalize(text, drop=(r'^\s*R\s*=\s*\d+', r'^\d')) == [' 1.0 2.0']
    # Not a regex, and not the text either: nothing is dropped.
    assert normalize(text, drop=('R = 3',)) == [' R = 3', '1234567', ' 1.0 2.0']


# ── the numeric comparison ────────────────────────────────────

def test_identical_lines_are_close():
    assert numclose('A 1.0 2.0', 'A 1.0 2.0', rtol=0.05, atol=0.5)


def test_a_difference_within_atol_is_a_match():
    """atol is ABSOLUTE and applies FIRST — this is what lets a value that is
    physically zero wobble around zero without failing."""
    assert numclose('A 0.0001', 'A 0.4', rtol=0.05, atol=0.5)


def test_a_difference_within_rtol_is_a_match():
    assert numclose('A 100.0', 'A 104.0', rtol=0.05, atol=0.5)


def test_a_difference_beyond_the_tolerance_is_not():
    assert not numclose('A 100.0', 'A 120.0', rtol=0.05, atol=0.5)


def test_the_tolerance_is_the_CALLERS_not_a_constant():
    """The point of the move: the numbers come from the plan."""
    assert not numclose('A 100.0', 'A 104.0', rtol=0.01, atol=0.5)
    assert numclose('A 100.0', 'A 104.0', rtol=0.05, atol=0.5)


def test_a_near_zero_pair_needs_only_atol():
    """``_NEARZERO``-style masking, stated as the arithmetic it is.

    Both sides tiny and unequal in RATIO but not in magnitude: the reference
    toolchain's own noise, and a ratio test alone would reject it.
    """
    assert numclose('A 0.0000001', 'A 0.0002', rtol=0.05, atol=0.5)


def test_a_different_NUMBER_of_numbers_is_not_close():
    """The line has a different shape, whatever the values look like."""
    assert not numclose('A 1.0 2.0', 'A 1.0', rtol=0.05, atol=0.5)


def test_a_structural_difference_is_not_close():
    """Same count, same values, different non-numeric text."""
    assert not numclose('DISPLACEMENT 1.0', 'VELOCITY 1.0',
                        rtol=0.05, atol=0.5)


def test_a_line_with_no_numbers_is_compared_exactly():
    assert numclose('NORMAL TERMINATION', 'NORMAL TERMINATION',
                    rtol=0.05, atol=0.5)
    assert not numclose('NORMAL TERMINATION', 'FATAL ERROR',
                        rtol=0.05, atol=0.5)


# ── the lockstep over the whole file ──────────────────────────

def test_an_identical_file_has_no_diffs():
    assert lockstep('A 1.0\nB 2.0\n', 'A 1.0\nB 2.0\n', drop=(),
                    rtol=0.05, atol=0.5) == []


def test_a_missing_line_is_reported_as_missing_not_as_a_value_diff():
    """Which side is short has to be visible: '(missing)' names it."""
    diffs = lockstep('A 1.0\n', 'A 1.0\nB 2.0\n', drop=(),
                     rtol=0.05, atol=0.5)

    assert len(diffs) == 1
    lineno, gen, base = diffs[0]
    assert gen == '(missing)'
    assert base == 'B 2.0'


def test_an_extra_line_is_reported_too():
    diffs = lockstep('A 1.0\nC 9.0\n', 'A 1.0\n', drop=(), rtol=0.05, atol=0.5)

    assert len(diffs) == 1
    assert diffs[0][1] == 'C 9.0'
    assert diffs[0][2] == '(missing)'


def test_a_volatile_line_difference_is_not_a_diff_when_declared():
    gen = 'HDR alpha\nA 1.0\n'
    base = 'HDR beta\nA 1.0\n'

    assert lockstep(gen, base, drop=(r'^HDR',), rtol=0.05, atol=0.5) == []
    assert len(lockstep(gen, base, drop=(), rtol=0.05, atol=0.5)) == 1


def test_a_volatility_the_tolerance_would_HAVE_swallowed_must_be_declared():
    """Why the volatile-line list is the corpus's own data and not a nicety.

    ``DATE: 2026-09-22`` and ``DATE: 2026-09-21`` differ by 1.0 against a
    magnitude of 22 — a ratio of 0.045, inside the 5% the corpus allows for
    its physics.  So the numeric comparison calls a one-day difference a
    match, and a generated file whose date differs from the golden's would
    compare equal if the corpus had not declared ``DATE:`` volatile.

    The tolerance cannot be tightened to catch it without rejecting real
    numeric drift, which is why the two are separate mechanisms.
    """
    gen = 'DATE: 2026-09-22\nA 1.0\n'
    base = 'DATE: 2026-09-21\nA 1.0\n'

    # Undeclared, the numbers are "close" and nothing is reported.
    assert lockstep(gen, base, drop=(), rtol=0.05, atol=0.5) == []
    # Declared, the line is dropped before any comparison happens.
    assert lockstep(gen, base, drop=(r'^\s*DATE:',), rtol=0.05, atol=0.5) == []


def test_a_numeric_difference_beyond_tolerance_is_a_diff_and_carries_both_lines():
    diffs = lockstep('A 100.0\n', 'A 200.0\n', drop=(), rtol=0.05, atol=0.5)

    assert diffs == [(0, 'A 100.0', 'A 200.0')]
