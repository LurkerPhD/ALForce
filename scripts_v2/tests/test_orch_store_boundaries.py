"""Regression coverage for orchestration decisions at the Store boundary."""
from argparse import Namespace
from types import SimpleNamespace

import pytest

from edd import config, store, todo_v2
from orch import bisect_activities, cli, edd_activities, fix_activities, tdd_activities
from orch.edd_types import F2cCheckFatalInput, EddWorkflowInput


def test_corpus_keys(tmp_path):
    cfg = tmp_path / 'example.json'
    cfg.write_text('{"target_dir":"build_sample"}')
    for resolve in (cli._resolve_cli_corpus, edd_activities._resolve_corpus,
                    fix_activities._resolve_corpus, bisect_activities._resolve_corpus):
        assert resolve(' build_sample ', str(cfg)) == 'sample'
        assert resolve('', str(cfg)) == 'sample'
    assert cli._build_tdd_input(Namespace(corpus='build_sample')).corpus == 'sample'


def test_attempt_budget(monkeypatch):
    assert config.Tuning().max_fix_attempts == EddWorkflowInput().max_fix_attempts
    monkeypatch.setattr(config.Tuning, 'load', lambda: config.Tuning(max_fix_attempts=7))
    for build in (cli._build_edd_input, cli._build_fix_input):
        assert build(Namespace()).max_fix_attempts == 7
        assert build(Namespace(max_fix_attempts=4)).max_fix_attempts == 4


def test_todo_uses_selected_db(tmp_path):
    db = tmp_path / 'selected.db'
    with store.Store(db) as s:
        s.todo.add(todo_v2.Entry(id='selected'))
    assert [e.id for e in todo_v2.parse(db)] == ['selected']
    assert tdd_activities._resolve_paths(str(tmp_path), str(db))[1] == db
    assert not (tmp_path / '.alforce').exists()


@pytest.mark.parametrize('status', ['F2C_FAIL', 'TODO'])
def test_fatal_gate_preserves_stems(tmp_path, monkeypatch, status):
    db = tmp_path / 'selected.db'
    with store.Store(db) as s:
        s.stems.replace_all('demo', {'nf_test/util.F': status})
        s.stems.set_fix_attempt('demo', 'nf_test/util.F', 3)
        before = list(map(tuple, s.conn.execute('SELECT * FROM stems')))
    ctx = SimpleNamespace(stem_status={}, target_dir=tmp_path,
                          cpp_candidates=tmp_path / 'cpp_candidates',
                          state_path=tmp_path / 'f2c_state.json')
    monkeypatch.setattr(edd_activities, '_build_ctx', lambda **kw: (ctx, tmp_path, db, 'demo'))
    result = edd_activities.u_f2c_check_fatal(F2cCheckFatalInput(config_path='demo.json'))
    with store.Store(db) as s:
        assert list(map(tuple, s.conn.execute('SELECT * FROM stems'))) == before
    assert result.ok == (status != 'F2C_FAIL')


@pytest.mark.parametrize('failed_log', [False, True])
def test_scan_reconciles_only_verified_conversion(tmp_path, monkeypatch, failed_log):
    from orch.edd_types import F2cScanPendingInput
    db = tmp_path / 'selected.db'
    key = 'nf_test/util.F'
    candidates = tmp_path / 'cpp_candidates'
    (candidates / 'nf_test').mkdir(parents=True)
    (candidates / 'nf_test/util.cpp').write_text('void util() {}')
    if failed_log:
        (tmp_path / 'pipeline.log').write_text('[FAIL] /tmp/nf_test/util.F\n')
    with store.Store(db) as s:
        s.stems.set_status('demo', key, 'F2C_FAIL')
        s.stems.set_fix_attempt('demo', key, 1)
    ctx = SimpleNamespace(cpp_candidates=candidates, tuning=config.Tuning())
    monkeypatch.setattr(edd_activities, '_build_ctx', lambda **kw: (ctx, tmp_path, db, 'demo'))
    scan = edd_activities.u_f2c_scan_pending(F2cScanPendingInput())
    assert scan.total_f2c_fail == int(failed_log)
    gate = edd_activities.u_f2c_check_fatal(F2cCheckFatalInput())
    assert gate.ok == (not failed_log)
    with store.Store(db) as s:
        assert s.stems.get_fix_attempt('demo', key) == 1
        assert s.stems.get_all('demo')[key] == ('F2C_FAIL' if failed_log else 'TODO')


@pytest.mark.parametrize('command', ['run', 'resume'])
@pytest.mark.parametrize('target', ['edd', 'fix', 'tdd', 'bisect'])
def test_cli_supplies_lifecycle_root(command, target, tmp_path, monkeypatch):
    from orch.bisect_workflow import build_bisect_input
    monkeypatch.chdir(tmp_path)
    build = {'edd': cli._build_edd_input, 'fix': cli._build_fix_input,
             'tdd': cli._build_tdd_input, 'bisect': build_bisect_input}[target]
    parser = cli.build_parser()
    assert build(parser.parse_args([command, target])).repo_root == str(config.PROJECT_ROOT)
    inp = build(parser.parse_args([command, target, '--repo-root', '.', '--db', 'custom.db']))
    assert inp.repo_root == str(tmp_path)
    assert inp.db_path == str(tmp_path / 'custom.db')
