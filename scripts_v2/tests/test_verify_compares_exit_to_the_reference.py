"""What the C++ exit status is compared against on the verdict edge.

Fortran only RECOMMENDS a process exit status, and the recommendation is an
aggregate, not a value: F2018 11.4 makes an integer stop-code the recommended
status, character/absent stop-codes and end-program-stmt the recommended zero,
and ERROR STOP -- with every other error termination (5.3.3) -- a
"processor-dependent nonzero value".  Two conforming processors therefore
disagree, and this repository measures the disagreement: an unterminated
list-directed READ against end-of-file exits 2 under gfortran and 24 under
ifort, stable across i4/i8.

So "expected 0" was never a property of the program; it was one processor's
answer.  These tests pin the rule that replaces it:

  1. the test's own declaration wins (``F2C_EXPECT_EXIT``, compiler-keyed when
     the two processors differ);
  2. failing that, a CLEAN exit is the expectation — and where the reference
     itself could not pass its own test, its exit status carries no
     information and is not a criterion in either direction;
  3. a reference killed by a signal is a crash, not an assertion, and is never
     adopted.

(2) skips ONE NUMBER the reference could not honour: the golden text is still
compared, and a crash still fails.  Two measured cases force the symmetry —
``minval(c, dim=1, mask=...)`` where ifort's reference exits 17 while the
standard (and gfortran, and the C++) answer the test's own value, and
``SIGN(-0.0)`` where the compilers differ BY DESIGN and the C++ correctly
reproduces ifx.  The verdict text is still C++ stdout vs the golden; none of
this loosens it.
"""

import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VERIFY = PROJECT_ROOT / 'scripts_v2' / 'flow' / 'verify.py'

# Deliberately not a name that exists in tests/e2e_single: these cases assert
# the fallback, and a real source's marker would answer first.
NAME = 'zz_verdict_exit_contract_probe'


def _exe(tmp_path, name, body):
    p = tmp_path / name
    p.write_text('#!/bin/sh\n' + body + '\n')
    p.chmod(0o755)
    return p


def _verdict(tmp_path, cpp_body, ref_body='same\n', ref_status='ok 0'):
    """Run the real verdict edge; return (verdict text, stderr)."""
    cpp = _exe(tmp_path, 'cpp', cpp_body)
    ref = tmp_path / 'ref.txt'
    ref.write_text(ref_body)
    status = tmp_path / 'ref_status.txt'
    status.write_text(ref_status + '\n')
    out = tmp_path / 'verdict.txt'
    p = subprocess.run(
        [sys.executable, str(VERIFY), NAME, str(cpp), str(ref), str(out),
         str(status)],
        capture_output=True, text=True, cwd=tmp_path)
    return out.read_text().strip(), p.stderr


def test_a_clean_reference_keeps_the_zero_criterion(tmp_path):
    """The ordinary case is unchanged: reference 0, C++ 0, same text."""
    verdict, err = _verdict(tmp_path, 'echo "same"')
    assert verdict == 'PASS', err


def test_a_nonzero_cpp_exit_still_fails_a_clean_reference(tmp_path):
    """A clean reference means a clean C++ exit; nothing was loosened."""
    verdict, err = _verdict(tmp_path, 'echo "same"\nexit 3')
    assert verdict == 'DIFF', err
    assert 'expected 0' in err


def test_a_failing_reference_does_not_raise_the_bar(tmp_path):
    """The C++ ran the same assertions; passing them is the criterion.

    A reference compiler's own failure is its bug, not the specification.
    Measured: gap_dg_minval_parameter_1 asserts the standard's CHARACTER
    identity for an all-false mask; gfortran and the C++ both answer it and
    ifort's reference exits 17. Demanding the C++ reproduce that failure
    would make a compiler bug the specification.
    """
    verdict, err = _verdict(tmp_path, 'exit 0', ref_body='', ref_status='ok 2')
    assert verdict == 'PASS', err


def test_the_literal_reference_status_is_not_pinned(tmp_path):
    """The NUMBER the reference exited with is never read as an expectation.

    Built for gfortran's 2 and ifort's 24 in the same shape: a rule that
    adopted the number would demand it of the C++ side and fail one of the two
    references it is meant to describe.
    """
    for _status in (2, 24):
        verdict, err = _verdict(tmp_path, 'echo "same"', ref_status=f'ok {_status}')
        assert verdict == 'PASS', f'{_status}: {err}'


def test_a_crashing_reference_is_not_adopted_as_an_expectation(tmp_path):
    """A signal death is a crash, not a declared failure status."""
    verdict, err = _verdict(tmp_path, 'echo "same"', ref_status='ok -11')
    assert verdict == 'PASS', err


def test_a_record_written_by_the_old_writer_still_reads_as_clean(tmp_path):
    """`ok` with no status predates this contract and means a clean exit."""
    verdict, err = _verdict(tmp_path, 'echo "same"', ref_status='ok')
    assert verdict == 'PASS', err


def test_a_reference_timeout_is_never_compared(tmp_path):
    """Unchanged: a timed-out reference leaves no golden to compare against."""
    verdict, err = _verdict(tmp_path, 'echo "same"', ref_status='TIMEOUT')
    assert verdict == 'TIMEOUT', err
    assert 'timed out' in err


@pytest.mark.parametrize('cpp_exit,expected', [(0, 'PASS'), (2, 'PASS')])
def test_a_failing_reference_is_never_a_demand(tmp_path, cpp_exit, expected):
    """The exit status is not a criterion in EITHER direction here.

    Exit 0 because the C++ may satisfy the assertion the reference could not
    (the minval case); exit 2 because the C++ may legitimately reproduce a
    per-compiler behaviour the reference itself exhibits (the SIGN case).
    What is skipped is one number the reference could not honour — the golden
    TEXT is still compared, and a crash is still a failure.
    """
    verdict, err = _verdict(tmp_path, f'exit {cpp_exit}', ref_body='',
                            ref_status='ok 2')
    assert verdict == expected, err


def test_a_crashing_cpp_still_fails_a_failing_reference(tmp_path):
    """The skip is the EXIT NUMBER, never a crash."""
    verdict, err = _verdict(tmp_path, 'kill -SEGV $$', ref_body='',
                            ref_status='ok 2')
    assert verdict == 'DIFF', err
    assert 'signal' in err.lower()


def test_the_golden_text_is_still_compared(tmp_path):
    """A failing reference leaves a golden that the C++ must still match."""
    verdict, err = _verdict(tmp_path, 'echo "wrong"', ref_body='right\n',
                            ref_status='ok 2')
    assert verdict == 'DIFF', err


def test_a_clean_reference_still_rejects_a_failing_cpp(tmp_path):
    """The direction that IS a real defect is unchanged and must stay red."""
    verdict, err = _verdict(tmp_path, 'echo same\nexit 5', ref_status='ok 0')
    assert verdict == 'DIFF', err
    assert 'expected 0' in err
