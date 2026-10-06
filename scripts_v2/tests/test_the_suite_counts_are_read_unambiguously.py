"""The suite's own summary line is an interface, and it was being misread.

``BenchCounts.parse`` is how the flow learns how many cases a benchmark run
passed.  Measured on the three corpora's own output:

* LAPACK prints ``PASS: 215, FAIL: 0, TOTAL: 215`` and the parser did
  ``int(s.split()[1])`` — ``int('215,')`` raises, the count stays 0;
* MYSTRAN prints its summary colour-wrapped, so the line does not even start
  with ``PASS:`` and the count stays 0;
* only NASTRAN's plain indented ``  PASS: 132`` was read.

So two of the three corpora reported zero passing cases every run, and
nothing noticed — because the verdict never came from the counts.  It came
from the process returncode plus the ``FAIL `` lines, which are uncoloured in
all three.  A count nobody reads is a count nobody checks.

The fix has two halves and both are tested here:

1. the counts line is matched with a pattern that tolerates what a real
   summary line looks like (a comma, a surrounding colour escape);
2. ``is_clean()`` stops calling a run clean when it saw nothing at all — the
   same non-vacuity rule the plan enforces, at the level of the count.
"""

from __future__ import annotations

from alcorpora.verify.counts import BenchCounts

_LAPACK = 'PASS: 215, FAIL: 0, TOTAL: 215'
_MYSTRAN = '\033[32mPASS: 485, FAIL: 0, TOTAL: 485\033[0m'
_NASTRAN = '  PASS: 132'


# ── the counts a real summary line carries ────────────────────

def test_a_comma_after_the_count_does_not_hide_it():
    """LAPACK's spelling.  Today this reads as zero passing cases."""
    assert BenchCounts.parse(_LAPACK).p == 215


def test_a_colour_wrapped_summary_line_is_read():
    """MYSTRAN's spelling.  Today the line is not even recognised."""
    assert BenchCounts.parse(_MYSTRAN).p == 485


def test_the_plain_indented_line_still_reads():
    """NASTRAN's spelling, which happened to work — keep it working."""
    assert BenchCounts.parse(_NASTRAN).p == 132


def test_a_colour_wrapped_FAILURE_is_read_as_a_failure():
    """Stripping colour must not be able to hide one.

    If the fix were "strip the escapes before matching", a coloured ``FAIL``
    would become invisible — the opposite defect, and a worse one.  Colour is
    removed, then matched, so this is strictly stronger than reading the raw
    text.
    """
    out = '\033[31mFAIL D01-00-0A (2 diffs, 1.0s)\033[0m\n' + _NASTRAN
    bc = BenchCounts.parse(out)

    assert bc.diff == 1
    assert not bc.is_clean()


# ── V0 at the count level: nothing seen is not a pass ─────────

def test_a_run_that_reported_nothing_is_not_clean():
    """``p=0, diff=0, crash=0, timeout=0`` used to read as clean.

    That is the whole failure mode: a run whose results nobody could see is
    indistinguishable from a run that passed, and the origin it generates
    then judges every later batch.
    """
    empty = BenchCounts.parse('')

    assert empty.p == 0
    assert not empty.is_clean()


def test_a_run_with_one_pass_and_no_failures_is_clean():
    assert BenchCounts.parse('PASS: 1, FAIL: 0, TOTAL: 1').is_clean()


def test_a_total_with_no_passes_is_not_clean():
    """``PASS: 0, FAIL: 0, TOTAL: 132`` is a suite that ran nothing."""
    bc = BenchCounts.parse('PASS: 0, FAIL: 0, TOTAL: 132')

    assert bc.total == 132
    assert not bc.is_clean()


# ── the other counts keep their meaning ───────────────────────

def test_the_failure_vocabulary_still_maps_to_its_counts():
    out = ('CRASHED D02-01-1A (1.0s)\n'
           'TIMEOUT D02-02-1A (300.0s > 300s)\n'
           'SLOW D02-03-1A (60.0s > 30.0s)\n'
           'FAIL D02-04-1A (3 diffs, 4.0s)\n'
           'PASS: 128, FAIL: 4, TOTAL: 132')
    bc = BenchCounts.parse(out)

    assert (bc.crash, bc.timeout, bc.diff, bc.p) == (1, 2, 1, 128)
    assert bc.total == 132


def test_the_summary_FAIL_is_not_folded_into_the_diff_count():
    """They are different quantities, and merging them double-counts.

    NASTRAN's summary prints ``FAIL: {fail + timeout + crash}``, so on this
    fixture it reads 4 while only ONE case was a diff.  Folding the summary
    into ``diff`` would report four diffs for one, and would count every
    timeout twice.
    """
    out = ('TIMEOUT D02-02-1A (300.0s > 300s)\n'
           'SLOW D02-03-1A (60.0s > 30.0s)\n'
           'FAIL D02-04-1A (3 diffs, 4.0s)\n'
           'PASS: 128, FAIL: 4, TOTAL: 132')
    bc = BenchCounts.parse(out)

    # diff 1 + timeout 2 = the 3 non-passing cases; the summary's 4th comes
    # from a CRASHED line this fixture does not have, and stays unclaimed
    # rather than being attributed to the wrong kind.
    assert bc.diff == 1
    assert bc.timeout == 2
    assert bc.p == 128
