"""A verdict with no checks behind it is not a pass.

LAPACK's verdict is its OWN aggregate table — 5,444,421 LAPACK and 315,872
BLAS checks, each driver printing its own residuals — and the harness reads
it out of ctest's output.  Two ways to lose it silently, both measured on
the generated tree, and both producing a GREEN run with every count at zero:

1. `ctest --output-on-failure` forwards a test's output only when it FAILED,
   so on a green run the table never reaches the parser. The run reported
   215/215 passed with `lapack_run: 0`.
2. `ctest -V` prefixes every line of a test's output with `<n>: `, so a
   pattern anchored at the line start matches nothing — the table is present
   and still unread.

`_ok_from` now requires the counts to be non-zero, which is what turns
either failure into a loud one instead of a verdict nobody can contradict.
"""

from __future__ import annotations

from pathlib import Path

from scripts_v2.edd import bench_suite
from scripts_v2.verification_plan import VerificationPlan

#: The corpus's own plan: where its section pattern and its floors live now.
_REPO = Path(__file__).resolve().parents[2]
_PLAN = VerificationPlan.load(_REPO / 'build_lapack' / 'verification_plan.json')


def _section_pattern() -> str:
    for a in _PLAN.assertions:
        if a.get('section_pattern'):
            return a['section_pattern']
    raise AssertionError('the plan declares no section pattern')


def _read(text: str) -> dict:
    return bench_suite.read_table(text, _section_pattern())


_TABLE = """\
1:   ----------------- LAPACK: Default API and Extended API (_64) -----------------
1:   SUMMARY                nb test run      numerical error          other error
1:   --> ALL PRECISIONS         5444421          0   (0.00%)          0   (0.00%)
1:   ------------------ BLAS: Default API and Extended API (_64) ------------------
1:   --> ALL PRECISIONS          315872          0   (0.00%)          0   (0.00%)
1: 100% tests passed, 0 tests failed out of 215
"""


def test_the_ctest_line_prefix_is_stripped():
    """`ctest -V` writes `<n>: ` in front of every line of test output."""
    got = _read(_TABLE)
    assert got['LAPACK']['run'] == 5444421
    assert got['BLAS']['run'] == 315872


def test_an_unread_table_is_not_a_pass():
    """The counts being zero means the table was NOT READ, not that it was
    clean — and a self-verifying corpus must never accept that."""
    empty = _TABLE.replace('5444421', '0').replace('315872', '0')
    assert bench_suite.check_self_reports(_PLAN, empty)


def test_a_read_table_with_no_errors_is_a_pass():
    assert bench_suite.check_self_reports(_PLAN, _TABLE) == []


def test_a_numerical_error_still_fails():
    bad = _TABLE.replace('5444421          0', '5444421          7')
    assert bench_suite.check_self_reports(_PLAN, bad)


def test_the_suite_is_run_VERBOSELY():
    """`--output-on-failure` hides the table on exactly the runs that matter."""
    argv = list(_PLAN.run.argv)

    assert '-V' in argv, argv
    assert '--output-on-failure' not in argv, argv
