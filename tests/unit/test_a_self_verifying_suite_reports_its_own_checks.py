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

import sys
from pathlib import Path

import pytest

SCRIPTS = (Path(__file__).resolve().parents[2] / '.github' / 'skills'
           / 'lapack-benchmark' / 'scripts')
sys.path.insert(0, str(SCRIPTS))

import benchmark_lapack as bench  # noqa: E402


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
    lap, blas = bench.parse_summary(_TABLE)
    assert lap['run'] == 5444421
    assert blas['run'] == 315872


def test_an_unread_table_is_not_a_pass():
    """The counts being zero means the table was NOT READ, not that it was
    clean — and a self-verifying corpus must never accept that."""
    empty = bench._counts()
    assert not bench._ok_from(empty, empty, passed=215, failed=0)


def test_a_read_table_with_no_errors_is_a_pass():
    lap = {'run': 5444421, 'numerr': 0, 'otherr': 0}
    blas = {'run': 315872, 'numerr': 0, 'otherr': 0}
    assert bench._ok_from(lap, blas, passed=215, failed=0)


def test_a_numerical_error_still_fails():
    lap = {'run': 5444421, 'numerr': 7, 'otherr': 0}
    blas = {'run': 315872, 'numerr': 0, 'otherr': 0}
    assert not bench._ok_from(lap, blas, passed=215, failed=0)


def test_the_suite_is_run_VERBOSELY(tmp_path):
    """`--output-on-failure` hides the table on exactly the runs that matter."""
    seen: list[list[str]] = []

    class _Proc:
        returncode = 0
        stdout = ''
        stderr = ''

    def _run(cmd, **kw):
        seen.append(list(cmd))
        return _Proc()

    real = bench.subprocess.run
    bench.subprocess.run = _run
    try:
        bench.run_suite(tmp_path, 4, None, 60, False)
    finally:
        bench.subprocess.run = real
    assert '-V' in seen[0], seen[0]
    assert '--output-on-failure' not in seen[0]
