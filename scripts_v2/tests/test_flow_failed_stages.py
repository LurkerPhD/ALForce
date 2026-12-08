"""Tests for the flow engine's Ninja-FAILED parser (flow/run.py).

A failed build edge must be attributed to its test, or the run falls back to
``gen/<t>/verdict.txt`` — a file the FAILED edge never rewrites — and reports
the previous PASS.  Ninja >= 1.13 prefixes the exit code
(``FAILED: [code=1] <output>``), which made ``split()[0]`` yield ``[code=1]``
and match nothing: every build failure became invisible.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flow.run import _failed_stages  # noqa: E402
from edd import runner  # noqa: E402

_TESTS = ['alpha', 'beta']


def _stages(out):
    return _failed_stages(out, _TESTS, 'gfortran')


def test_convert_fail_new_and_old_format():
    """Convert edge, with and without the ninja >= 1.13 exit-code prefix."""
    assert _stages('FAILED: [code=1] gen/alpha/alpha.cpp\n') == {
        'alpha': runner.CONVERT_FAIL}
    assert _stages('FAILED: gen/alpha/alpha.h\n') == {
        'alpha': runner.CONVERT_FAIL}


def test_cpp_build_fail_compile_and_link():
    """The C++ compile edge (``.cpp.o``) and the link edge both mean the
    generated program failed to build."""
    assert _stages('FAILED: [code=1] '
                   'CMakeFiles/f2c_alpha_cpp.dir/gen/alpha/alpha.cpp.o\n') == {
        'alpha': runner.CPP_BUILD_FAIL}
    assert _stages('FAILED: [code=1] gen/alpha/f2c_alpha_cpp\n') == {
        'alpha': runner.CPP_BUILD_FAIL}


def test_cpp_build_fail_old_format():
    assert _stages('FAILED: '
                   'CMakeFiles/f2c_alpha_cpp.dir/gen/alpha/alpha.cpp.o\n') == {
        'alpha': runner.CPP_BUILD_FAIL}


def test_macro_matrix_compile_failures_are_attributed():
    assert _stages('FAILED: [code=1] '
                   'CMakeFiles/f2c_alpha_matrix_wide_cpp.dir/gen/alpha/alpha.cpp.o\n') == {
        'alpha': runner.CPP_BUILD_FAIL}
    assert _stages('FAILED: [code=1] '
                   'CMakeFiles/f2c_beta_matrix_wide_ref.dir/ref.f90.o\n') == {
        'beta': runner.FORTRAN_BUILD_FAIL}
    assert _stages('FAILED: [code=1] '
                   'gen/alpha/f2c_alpha_matrix_wide_cpp\n') == {
        'alpha': runner.CPP_BUILD_FAIL}
    assert _stages('FAILED: [code=1] '
                   'gen/beta/f2c_beta_matrix_wide_ref\n') == {
        'beta': runner.FORTRAN_BUILD_FAIL}


def test_nested_e2e_multi_compile_failures_are_attributed():
    """Non-matrix and matrix e2e_multi object outputs include cmake/<t>/."""
    assert _stages('FAILED: [code=1] '
                   'cmake/alpha/CMakeFiles/'
                   'f2c_alpha_cpp.dir/__/__/gen/alpha/consumer.cpp.o\n') == {
        'alpha': runner.CPP_BUILD_FAIL}
    assert _stages('FAILED: [code=1] '
                   'cmake/beta/CMakeFiles/'
                   'f2c_beta_gfortran.dir/provider.F90.o\n') == {
        'beta': runner.FORTRAN_BUILD_FAIL}
    assert _stages('FAILED: [code=1] '
                   'cmake/alpha/CMakeFiles/'
                   'f2c_alpha_matrix_wide_cpp.dir/__/__/gen/alpha/consumer.cpp.o\n') == {
        'alpha': runner.CPP_BUILD_FAIL}
    assert _stages('FAILED: [code=1] '
                   'cmake/beta/CMakeFiles/'
                   'f2c_beta_matrix_wide_ref.dir/provider.F90.o\n') == {
        'beta': runner.FORTRAN_BUILD_FAIL}


def test_fortran_build_fail_new_and_old_format():
    assert _stages('FAILED: [code=1] '
                   'CMakeFiles/f2c_beta_gfortran.dir/x.o\n') == {
        'beta': runner.FORTRAN_BUILD_FAIL}
    assert _stages('FAILED: gen/beta/f2c_beta_gfortran\n') == {
        'beta': runner.FORTRAN_BUILD_FAIL}


def test_no_failure_yields_empty():
    assert _stages('ninja: no work to do.\n') == {}


def test_independent_failures_in_one_run():
    out = ('FAILED: [code=1] gen/alpha/alpha.cpp\n'
           'FAILED: [code=1] '
           'CMakeFiles/f2c_beta_cpp.dir/gen/beta/beta.cpp.o\n')
    assert _stages(out) == {'alpha': runner.CONVERT_FAIL,
                            'beta': runner.CPP_BUILD_FAIL}


def test_unrelated_output_is_not_attributed():
    """A FAILED edge for something else must not be blamed on a test."""
    assert _stages('FAILED: [code=1] some/other/target.o\n') == {}


def test_convert_edge_is_not_confused_with_the_compile_edge():
    """``gen/<t>/<t>.cpp.o`` is a C++ build failure, NOT a conversion
    failure — the convert-edge match is exact for exactly this reason."""
    assert _stages('FAILED: [code=1] '
                   'CMakeFiles/f2c_alpha_cpp.dir/gen/alpha/alpha.cpp.o\n') == {
        'alpha': runner.CPP_BUILD_FAIL}
