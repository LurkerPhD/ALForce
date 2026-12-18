import sys

import pytest

from scripts_v2 import test as test_cli


def test_suite_file_returns_existing_stems_and_rejects_missing(tmp_path):
    suite = tmp_path / 'small.txt'
    suite.write_text('# comment\nalpha\nmissing\n\n')

    with pytest.raises(ValueError, match='NOT_FOUND.*missing'):
        test_cli._read_suite(suite, {'alpha', 'beta'})


def test_suite_file_preserves_manifest_order(tmp_path):
    suite = tmp_path / 'small.txt'
    suite.write_text('beta\nalpha\n')

    assert test_cli._read_suite(suite, {'alpha', 'beta'}) == ['beta', 'alpha']


def test_run_cli_parses_affected_base_and_mode(monkeypatch):
    captured = {}

    def capture(args):
        captured.update(vars(args))
        return 0

    monkeypatch.setattr(test_cli, 'cmd_run', capture)
    monkeypatch.setattr(sys, 'argv', ['test.py', 'run', '--affected',
                                     '--base', 'HEAD~2', '--mode', 'matrix'])

    assert test_cli.main() == 0
    assert captured['affected'] is True
    assert captured['base'] == 'HEAD~2'
    assert captured['mode'] == 'matrix'


def test_empty_affected_selection_stays_empty_with_kind_filter(monkeypatch):
    monkeypatch.setattr(test_cli.runner, 'discover_tests', lambda: ['full_case'])
    monkeypatch.setattr(test_cli.runner, 'classify_test', lambda _test: 'e2e_single')

    assert test_cli._filter_kind([], 'e2e_single') == []
    assert test_cli._filter_kind(None, 'e2e_single') == ['full_case']


def test_affected_mode_respects_explicit_fc_and_i(monkeypatch, tmp_path):
    calls = []
    todo = tmp_path / '.alforce/state.db'
    monkeypatch.setattr(test_cli, 'TODO_PATH', todo)
    monkeypatch.setattr(test_cli, '_apply_test_dir', lambda _a: 0)
    monkeypatch.setattr(test_cli, '_resolve_affected',
                        lambda _b: (['case_a'], 'coverage-index function selection', 0))
    monkeypatch.setattr(test_cli, '_report', lambda *_a, **_k: [])
    monkeypatch.setattr(test_cli.lock, 'acquire', lambda: None)
    monkeypatch.setattr(test_cli.lock, 'release', lambda: None)
    monkeypatch.setattr(test_cli.verify, 'sync_todo_v2_incremental',
                        lambda _r, todo_path=None: None)
    monkeypatch.setattr(test_cli.runner, 'save_results', lambda _r: None)
    monkeypatch.setattr(test_cli.runner, 'classify_test', lambda _t: 'e2e_single')

    def fake_run_all(tests, *, fc=None, int8=None, **_kwargs):
        calls.append((tests, fc, int8))
        return [
            test_cli.runner.RunResult(t, fc or 'gfortran', bool(int8 == 8), test_cli.runner.PASS)
            for t in (tests or [])
        ]

    monkeypatch.setattr(test_cli.runner, 'run_all', fake_run_all)

    monkeypatch.setattr(sys, 'argv', ['test.py', 'run', '--affected',
                                     '--mode', 'matrix', '--fc', 'gfortran'])
    assert test_cli.main() == 0

    monkeypatch.setattr(sys, 'argv', ['test.py', 'run', '--affected',
                                     '--mode', 'fast', '-i', '8'])
    assert test_cli.main() == 0

    monkeypatch.setattr(sys, 'argv', ['test.py', 'run', '--affected'])
    assert test_cli.main() == 0

    assert calls == [
        (['case_a'], 'gfortran', None),
        (['case_a'], 'gfortran', 8),
        (['case_a'], 'gfortran', 4),
    ]


def test_affected_no_changes_exits_zero_without_running_all(monkeypatch, tmp_path):
    todo = tmp_path / '.alforce/state.db'
    monkeypatch.setattr(test_cli, 'TODO_PATH', todo)
    monkeypatch.setattr(test_cli, '_apply_test_dir', lambda _a: 0)
    monkeypatch.setattr(test_cli, '_resolve_affected',
                        lambda _b: ([], 'no src changes', 0))
    monkeypatch.setattr(test_cli.lock, 'acquire', lambda: None)
    monkeypatch.setattr(test_cli.lock, 'release', lambda: None)
    monkeypatch.setattr(test_cli.runner, 'run_all',
                        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError('should not run')))
    monkeypatch.setattr(sys, 'argv', ['test.py', 'run', '--affected'])

    assert test_cli.main() == 0
