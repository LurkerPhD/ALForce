"""Tests for the error-to-test Fortran-build constraint (edd/verify.py).

A gap test is only legal when its FORTRAN reference builds and runs: if
the case itself fails to build as Fortran, "alforce fails" is a false
positive (there is no reference to compare against), so the extraction
must reject it.
"""
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from edd import lock as lock_mod  # noqa: E402
from edd import verify  # noqa: E402
from edd import runner  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_build_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(lock_mod, '_lock_path', lambda: tmp_path / '.test_build.lock')


def _mk(status):
    return runner.RunResult('t', 'gfortran', False, status)


def test_verify_fails_rejects_fortran_build_fail(monkeypatch, capsys):
    """FORTRAN_BUILD_FAIL ⇒ the case is broken, not a reproduced gap."""
    monkeypatch.setattr(verify.runner, 'run_all',
                        lambda *a, **k: [_mk(runner.FORTRAN_BUILD_FAIL),
                                         _mk(runner.FORTRAN_BUILD_FAIL)])
    assert verify.verify_test_fails('t') is False
    out = capsys.readouterr().out
    assert 'FORTRAN build failed' in out and 'invalid' in out


def test_verify_fails_rejects_if_any_config_fortran_fails(monkeypatch):
    """One config failing to build Fortran poisons the whole case."""
    monkeypatch.setattr(verify.runner, 'run_all',
                        lambda *a, **k: [_mk(runner.CPP_BUILD_FAIL),
                                         _mk(runner.FORTRAN_BUILD_FAIL)])
    assert verify.verify_test_fails('t') is False


def test_verify_fails_rejects_fortran_fail_with_log_diagnosis(
        monkeypatch, capsys, tmp_path):
    """Rejection must surface WHY the Fortran reference cannot build (e.g.
    a ``/*`` in a fixed-form comment tripping ``gfortran -cpp``), so the
    extractor can fix the case instead of blindly re-extracting it."""
    monkeypatch.setattr(verify.runner, 'run_all',
                        lambda *a, **k: [_mk(runner.FORTRAN_BUILD_FAIL)])
    bd = tmp_path / 'build_test_v2_i4_gfortran'
    bd.mkdir()
    (bd / 'cmake_build.log').write_text(
        'FAILED: .../bd1.f-pp.f\n'
        'Error: unterminated comment\n')
    monkeypatch.setattr(verify, 'PROJECT_ROOT', tmp_path)
    assert verify.verify_test_fails('t') is False
    out = capsys.readouterr().out
    assert 'unterminated comment' in out


def test_verify_fails_accepts_cpp_build_fail(monkeypatch):
    """C++ build failure on a working Fortran baseline is a legal gap."""
    monkeypatch.setattr(verify.runner, 'run_all',
                        lambda *a, **k: [_mk(runner.CPP_BUILD_FAIL)])
    assert verify.verify_test_fails('t') is True


def test_verify_fails_accepts_diff(monkeypatch):
    monkeypatch.setattr(verify.runner, 'run_all',
                        lambda *a, **k: [_mk(runner.DIFF)])
    assert verify.verify_test_fails('t') is True


def test_verify_fails_rejects_all_pass(monkeypatch, capsys):
    """alforce PASSES ⇒ no gap reproduced — invalid."""
    monkeypatch.setattr(verify.runner, 'run_all',
                        lambda *a, **k: [_mk(runner.PASS)])
    assert verify.verify_test_fails('t') is False
    assert 'PASSES' in capsys.readouterr().out
