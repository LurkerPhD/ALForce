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

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _strip_ansi(text):
    return _ANSI_RE.sub("", text)


def _mk(status, test='t', config='i4_gfortran'):
    fc = config.split('_', 1)[1]
    return runner.RunResult(test, fc, config.startswith('i8'), status)


def _prog(results, verbose=True):
    """A live TestProgress pre-fed with *results* (as if the runner had
    streamed them) — mirrors what cmd_run does across the 4 configs.

    One 'diff' phase sized len(results); each result updates the stem
    table and advances the phase by one."""
    p = progress.TestProgress(verbose=verbose)
    p.phase('diff', len(results))
    for r in results:
        p.update(r)
        p.phase_done(1)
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
    # counts live only in the summary table — the bar shows stem+op
    assert 'PASS' not in out
    # the failure got a permanent line, config-tagged
    assert re.search(r'DIFF\s+b \[i8_ifort\]', out)
    # PASS/SKIP only refreshed the bar — the single permanent line is
    # the DIFF (no index; status word starts the line).
    permanent = [l for l in out.splitlines()
                 if re.match(r'DIFF\s+b \[i8_ifort\]', l.strip())]
    assert len(permanent) == 1 and 'b [i8_ifort]' in permanent[0]

    bad = v2test._report(results, prog)
    out2 = _strip_ansi(capsys.readouterr().out)
    assert 'Results' in out2  # summary table
    assert bad == [r for r in results if r.status == runner.DIFF]


def test_report_default_shows_failure_list(capsys):
    results = [_mk(runner.PASS, 'a'), _mk(runner.BUILD_FAIL, 'b')]
    prog = _prog(results, verbose=False)  # non-verbose: no live bar
    v2test._report(results, prog)
    out = _strip_ansi(capsys.readouterr().out)
    assert 'BUILD_FAIL' in out and 'b' in out and '[i4_gfortran]' in out
    assert 'results:' in out  # summary line
    assert 'Results' in out  # summary table


def test_report_verbose_failure_line_not_duplicated(capsys):
    """A DIFF result appears once as a permanent line, not twice."""
    results = [_mk(runner.DIFF, 'b', 'i8_ifort')]
    prog = _prog(results, verbose=True)
    v2test._report(results, prog)
    out = _strip_ansi(capsys.readouterr().out)
    assert '[FAIL]' not in out
    assert out.count('DIFF b [i8_ifort]') == 1


def test_report_nonverbose_failure_not_duplicated(capsys):
    """Non-verbose mode prints each failure ONCE (in the finish list), not
    also during update() — regression for the doubled failure lines."""
    results = [_mk(runner.DIFF, 'b', 'i8_ifort')]
    prog = _prog(results, verbose=False)
    v2test._report(results, prog)
    out = _strip_ansi(capsys.readouterr().out)
    assert out.count('DIFF b [i8_ifort]') == 1


def test_report_counts_stage_statuses(capsys):
    """The summary line shows each stage failure with its own identifier."""
    results = [
        _mk(runner.CONVERT_FAIL, 'a', 'i4_gfortran'),
        _mk(runner.CPP_BUILD_FAIL, 'b', 'i4_gfortran'),
        _mk(runner.FORTRAN_BUILD_FAIL, 'c', 'i4_gfortran'),
    ]
    prog = _prog(results, verbose=False)
    v2test._report(results, prog)
    out = _strip_ansi(capsys.readouterr().out)
    assert 'CONVERT_FAIL' in out and 'CPP_BUILD_FAIL' in out
    assert 'FORTRAN_BUILD_FAIL' in out


def test_summary_table_folds_per_stem(capsys):
    """The grouped table counts STEMS (unique test names, worst status
    across configs), not (test × config) result rows."""
    # 3 unique stems across 6 results: a PASS in 2 configs → PASS;
    # b DIFF in one, PASS in another → DIFF (worst); c BUILD_FAIL once.
    results = [
        _mk(runner.PASS, 'a', 'i4_gfortran'),
        _mk(runner.PASS, 'a', 'i4_ifort'),
        _mk(runner.PASS, 'b', 'i4_gfortran'),
        _mk(runner.DIFF, 'b', 'i4_ifort'),
        _mk(runner.PASS, 'c', 'i4_gfortran'),
        _mk(runner.BUILD_FAIL, 'c', 'i4_ifort'),
    ]
    progress.summary_table(results)
    out = _strip_ansi(capsys.readouterr().out)
    # Total row folds to 3 stems: 1 PASS + 1 DIFF + 1 BUILD_FAIL
    total_line = [l for l in out.splitlines() if 'Total' in l][-1]
    assert re.search(r'Total\s+3\s+1\s+1\s+1\s+0', total_line), total_line
