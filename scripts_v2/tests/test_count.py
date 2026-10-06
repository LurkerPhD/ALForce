"""Tests for ALForce's own counting: stem stats and the test-result summary.

The project-level counting — ``BenchCounts`` over a benchmark's PASS/FAIL/TOTAL
summary — is PDD's and lives in ``alcorpora.verify.counts``; its tests live
with it, in ALCorpora.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import count  # noqa: E402


# ── StemStats ─────────────────────────────────────────────────
def test_stem_stats_from_status():
    s = count.StemStats.from_status(
        {'a': 'PASS', 'b': 'PASS', 'c': 'BUILD_FAIL', 'd': 'DIFF',
         'e': 'TIMEOUT', 'f': 'F2C_FAIL', 'g': 'TODO', 'h': 'WIP'})
    assert s.pass_n == 2
    assert s.build_fail == 1
    assert s.runtime_fail == 2   # DIFF + TIMEOUT
    assert s.f2c_fail == 1
    assert s.total == 6          # TODO/WIP excluded


def test_stem_stats_empty_line():
    s = count.StemStats()
    assert s.total == 0            # data: nothing counted
    line = s.line()
    assert '0' in line             # render carries the zero total


def test_stem_stats_line_contains_counts():
    s = count.StemStats.from_status({'a': 'PASS', 'b': 'PASS',
                                     'c': 'BUILD_FAIL'})
    # the counts are the semantics
    assert (s.pass_n, s.build_fail, s.total) == (2, 1, 3)
    line = s.line()
    # render carries the counts (values, not the percentage format)
    assert '2' in line and '1' in line and '3' in line


# ── test_summary ──────────────────────────────────────────────
def test_test_summary():
    import re
    class R:
        def __init__(self, status):
            self.status = status
    out = count.test_summary([R('PASS'), R('PASS'), R('DIFF'),
                              R('BUILD_FAIL'), R('TIMEOUT'), R('SKIP')])
    plain = re.sub(r'\x1b\[[0-9;]*m', '', out)
    # semantic anchors: total plus per-status "count STATUS" pairs —
    # not the exact joined-line layout
    assert '6 tests' in plain
    for frag in ('2 PASS', '1 DIFF', '1 BUILD_FAIL', '1 TIMEOUT', '1 SKIP'):
        assert frag in plain, frag


def test_test_summary_includes_stage_statuses():
    import re
    class R:
        def __init__(self, status):
            self.status = status
    out = count.test_summary([R('PASS'), R('CONVERT_FAIL'),
                              R('CPP_BUILD_FAIL'), R('FORTRAN_BUILD_FAIL')])
    plain = re.sub(r'\x1b\[[0-9;]*m', '', out)
    assert '1 PASS' in plain and '1 CONVERT_FAIL' in plain
    assert '1 CPP_BUILD_FAIL' in plain and '1 FORTRAN_BUILD_FAIL' in plain
