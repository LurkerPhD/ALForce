"""Tests for the CLI result reporter (scripts_v2/test.py::_report)."""
import importlib.util
import sys
import re
from pathlib import Path

import pytest

V2_TEST = Path(__file__).resolve().parents[1] / 'test.py'
sys.path.insert(0, str(V2_TEST.parent))

spec = importlib.util.spec_from_file_location('v2test_cli', V2_TEST)
v2test = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v2test)

from edd import runner  # noqa: E402


def _mk(status, test='t', config='i4_gfortran'):
    fc = config.split('_', 1)[1]
    return runner.RunResult(test, fc, config.startswith('i8'), status)


def test_report_verbose_progress_lines(capsys):
    results = [_mk(runner.PASS, 'a', 'i4_gfortran'),
               _mk(runner.DIFF, 'b', 'i8_ifort'),
               _mk(runner.SKIP, 'c', 'i4_gfortran')]
    bad = v2test._report(results, verbose=True)
    out = capsys.readouterr().out
    import re
    assert re.search(r'\[\s*1/3\]', out)
    assert re.search(r'\[\s*2/3\]', out)
    assert re.search(r'\[\s*3/3\]', out)
    assert 'PASS' in out and 'DIFF' in out
    # every line is config-tagged, not grouped by config
    lines = [l for l in out.splitlines()
             if re.search(r'\[\s*\d/3\]', l)]
    assert all('[i4_gfortran]' in l or '[i8_ifort]' in l for l in lines)
    assert bad == [r for r in results if r.status == runner.DIFF]


def test_report_default_shows_failure_list(capsys):
    results = [_mk(runner.PASS, 'a'), _mk(runner.BUILD_FAIL, 'b')]
    v2test._report(results, verbose=False)
    out = capsys.readouterr().out
    assert 'BUILD_FAIL' in out and 'b' in out and '[i4_gfortran]' in out
    # summary line present
    assert 'tests:' in out


def test_report_verbose_hides_duplicate_fail_list(capsys):
    """verbose shows the failure once (progress line); the separate
    [FAIL]-tagged list is only for non-verbose mode."""
    results = [_mk(runner.DIFF, 'b', 'i8_ifort')]
    v2test._report(results, verbose=True)
    out = capsys.readouterr().out
    assert '[FAIL]' not in out
    assert re.search(r'\[\s*1/1\].*DIFF', out)
