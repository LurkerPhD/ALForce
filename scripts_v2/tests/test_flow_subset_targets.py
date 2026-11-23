from pathlib import Path

import pytest

from scripts_v2.flow import run


def test_subset_maps_registered_tests_to_verdict_targets(tmp_path, monkeypatch):
    monkeypatch.setattr(
        run, '_run',
        lambda cmd, env=None: type('Result', (), {
            'stdout': '\n'.join([
                'f2c_alpha_verdict: phony',
                'f2c_beta_flow_verdict: phony',
                'all: phony',
            ]),
            'returncode': 0,
        })(),
    )

    assert run._targets_for_tests(tmp_path, ['alpha', 'beta']) == [
        'f2c_alpha_verdict', 'f2c_beta_flow_verdict']


def test_subset_rejects_a_test_without_a_verdict_target(tmp_path, monkeypatch):
    monkeypatch.setattr(
        run, '_run',
        lambda cmd, env=None: type('Result', (), {
            'stdout': 'f2c_alpha_verdict: phony\n',
            'returncode': 0,
        })(),
    )

    with pytest.raises(RuntimeError, match='beta'):
        run._targets_for_tests(tmp_path, ['alpha', 'beta'])


def test_switch_from_subset_to_full_reuses_configured_graph(tmp_path, monkeypatch):
    build = tmp_path / 'build'
    calls = []
    monkeypatch.setattr(run, 'build_dir', lambda *_: build)
    monkeypatch.setattr(run, '_blacklist', lambda: {})
    monkeypatch.setattr(run, '_foreign_source', lambda *_: None)
    monkeypatch.setattr(run, '_registered', lambda *_: ['alpha'])
    monkeypatch.setattr(run, '_cmake_fingerprint', lambda args, root: repr(args))
    monkeypatch.setattr(run, '_verdicts', lambda *_: {'alpha': 'PASS'})
    monkeypatch.setattr(run, '_ctest_names', lambda *_args, **_kwargs: {})

    def fake_run(command, env=None):
        calls.append(command)
        if command[0] == 'cmake':
            build.mkdir(parents=True, exist_ok=True)
            (build / 'build.ninja').write_text('')
        output = ('f2c_alpha_verdict: phony\n' if command[:3] ==
                  ['ninja', '-C', str(build)] and '-t' in command else '')
        return type('Result', (), {'stdout': output, 'stderr': '',
                                   'returncode': 0})()

    monkeypatch.setattr(run, '_run', fake_run)

    subset = run.run_config('gfortran', False, ['alpha'], tests_root=tmp_path)
    full = run.run_config('gfortran', False, None, tests_root=tmp_path)

    assert [result.status for result in subset] == [run.runner.PASS]
    assert [result.status for result in full] == [run.runner.PASS]
    assert sum(command[0] == 'cmake' for command in calls) == 1
    build_commands = [command for command in calls
                      if command[0] == 'ninja' and '-t' not in command]
    assert build_commands[0][-1] == 'f2c_alpha_verdict'
    assert build_commands[1] == ['ninja', '-C', str(build), '-k', '0']
