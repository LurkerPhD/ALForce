"""Tests for the CLI result reporter (scripts_v2/test.py::_report + the
edd.progress display policy module)."""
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

from edd import runner, progress  # noqa: E402


def _mk(status, test='t', config='i4_gfortran'):
    fc = config.split('_', 1)[1]
    return runner.RunResult(test, fc, config.startswith('i8'), status)


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _strip_ansi(text):
    return _ANSI_RE.sub("", text)


def _prog(results, verbose=True):
    """A live TestProgress pre-fed with *results* (as if the runner had
    streamed them) — mirrors what cmd_run does across the 4 configs."""
    p = progress.TestProgress(total=len(results), verbose=verbose)
    for r in results:
        p.update(r)
    return p


def test_report_verbose_progress_lines(capsys):
    results = [_mk(runner.PASS, 'a', 'i4_gfortran'),
               _mk(runner.DIFF, 'b', 'i8_ifort'),
               _mk(runner.SKIP, 'c', 'i4_gfortran')]
    prog = _prog(results, verbose=True)
    out = _strip_ansi(capsys.readouterr().out)  # the live bar during update()
    assert re.search(r'\[\s*1/3\]', out)
    assert re.search(r'\[\s*2/3\]', out)
    assert re.search(r'\[\s*3/3\]', out)
    assert 'PASS' in out and 'DIFF' in out
    # the failure got a permanent line, config-tagged
    assert re.search(r'\[\s*2/3\]\s+DIFF\s+b \[i8_ifort\]', out)
    # PASS/SKIP only refreshed the bar — the single permanent line is
    # the DIFF (splitlines splits on \r, so only count status-bearing
    # lines; the bar refreshes carry no status word after the index).
    permanent = [l for l in out.splitlines()
                 if re.search(r'\[\s*\d/3\]\s+(?:DIFF|BUILD_FAIL|TIMEOUT)', l)]
    assert len(permanent) == 1 and 'b [i8_ifort]' in permanent[0]

    bad = v2test._report(results, prog)
    out2 = capsys.readouterr().out
    assert 'Results' in out2  # summary table
    assert bad == [r for r in results if r.status == runner.DIFF]


def test_report_default_shows_failure_list(capsys):
    results = [_mk(runner.PASS, 'a'), _mk(runner.BUILD_FAIL, 'b')]
    prog = _prog(results, verbose=False)  # non-verbose: no live bar
    v2test._report(results, prog)
    out = capsys.readouterr().out
    assert 'BUILD_FAIL' in out and 'b' in out and '[i4_gfortran]' in out
    assert 'tests:' in out  # summary line
    assert 'Results' in out  # summary table


def test_report_verbose_failure_line_not_duplicated(capsys):
    """A DIFF result appears once as a permanent line, not twice."""
    results = [_mk(runner.DIFF, 'b', 'i8_ifort')]
    prog = _prog(results, verbose=True)
    v2test._report(results, prog)
    out = _strip_ansi(capsys.readouterr().out)
    assert '[FAIL]' not in out
    assert out.count('DIFF b [i8_ifort]') == 1
    assert re.search(r'\[\s*1/1\].*DIFF', out)


def test_summary_table_rows(capsys):
    """Grouped table: Test/Convert/Unit rows + Total, aggregated."""
    from edd import runner as _r
    # fabricate one of each kind (unit/convert_only via classify)
    results = [
        _r.RunResult('t1', 'gfortran', False, _r.PASS),
        _r.RunResult('t2', 'ifort', False, _r.DIFF),
        _r.RunResult('u1', 'gfortran', False, _r.PASS),
    ]
    progress.summary_table(results)
    out = capsys.readouterr().out
    assert 'Results' in out
    assert 'Total' in out
    assert 'Test' in out
