"""Cooperative EDD pauses never interrupt or repeat a durable step."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import mod, pause, state as st  # noqa: E402
from edd.modules import edd_mods, error_to_test_mods as et  # noqa: E402
from edd.modules import tdd_mods  # noqa: E402
import full_cpp_sweep as sweep  # noqa: E402


def test_batch_pause_and_resume_reuses_conversion(tmp_path, monkeypatch):
    control = pause.PauseControl(tmp_path)
    candidates = tmp_path / 'cpp_candidates'
    calls = []

    def convert(ctx, *, reset, force, explicit):
        calls.append('start conversion')
        control.request()
        candidates.mkdir()
        (candidates / 'a.cpp').write_text('// translated\n')
        (candidates / '_pipeline_done').touch()
        st.save_state(ctx.state_path, {'src/a.f90': st.STATE_TODO})
        calls.append('finish conversion')

    monkeypatch.setattr(edd_mods.reconcile.f2c, 'run', convert)
    monkeypatch.setattr(edd_mods.reconcile, 'newest_mtime', lambda *a: 0)
    ctx = SimpleNamespace(pause=control, args=SimpleNamespace(resume=True),
                          cpp_candidates=candidates, pass_wip_set=set,
                          state_path=tmp_path / 'f2c_state.json')
    assert edd_mods.edd_ensure_candidates(ctx) == mod.PAUSED
    assert calls == ['start conversion', 'finish conversion']
    control.acknowledge()
    ctx.pause = pause.PauseControl(tmp_path)
    assert edd_mods.edd_ensure_candidates(ctx) == mod.NEXT
    assert calls == ['start conversion', 'finish conversion']


def test_gap_checkpoint_resumes_without_extraction(tmp_path, monkeypatch):
    control = pause.PauseControl(tmp_path)
    control.request()
    ctx = SimpleNamespace(pause=control, args=SimpleNamespace(mode='release'),
                          key='src/a.f90', stem='a', baseline=False,
                          fail_status=st.STATE_F2C_FAIL, et_entry_id='gap_a',
                          state_path=tmp_path / 'f2c_state.json')
    from edd import agent
    import git_utils

    ctx.args.agent = 'claude'
    ctx.et_tests = {'unit': {'gap_a': 'tests/unit/gap_a.py'}}
    actions = []
    monkeypatch.setattr(et, 'git_head', lambda root: 'gap-commit')
    monkeypatch.setattr(et, 'git_config_user_name', lambda root: 'tester')
    monkeypatch.setattr(agent, 'agent_name', lambda name: name)
    monkeypatch.setattr(git_utils, 'git_commit', lambda *a, **kw: (0, ''))
    monkeypatch.setattr(et.todo_v2, 'upsert_entry', lambda p, e: actions.append(e.id))
    monkeypatch.setattr(et.gap_mod, 'archive_et_reports', lambda *a: None)
    assert et.et_commit(ctx) == mod.PAUSED
    assert actions == ['gap_a']
    control.acknowledge()
    resumed = SimpleNamespace(pause=pause.PauseControl(tmp_path),
                              args=ctx.args, state_path=ctx.state_path, fix=True)
    calls = []
    for step in ('et_tdd', 'et_verify_tdd', 'edd_reconvert', 'stem_keep_wip'):
        monkeypatch.setattr(mod.MODULES[step], 'run',
                            lambda c, step=step: calls.append(step) or mod.NEXT)
    assert et.edd_resume_repair(resumed) == mod.NEXT
    assert calls == ['et_tdd', 'et_verify_tdd', 'edd_reconvert', 'stem_keep_wip']
    assert resumed.et_entry_id == 'gap_a'
    assert resumed.pause.read_repair() is None


def test_tdd_child_stops_only_after_successful_commit(tmp_path, monkeypatch):
    control = pause.PauseControl(tmp_path)
    control.request()
    ctx = SimpleNamespace(root=tmp_path, args=SimpleNamespace(agent='claude', pause_request=control.request_path),
                          entry=SimpleNamespace(id='gap_a'), report=None)
    monkeypatch.setattr(tdd_mods, 'git_config_user_name', lambda root: 'tester')
    monkeypatch.setattr(tdd_mods, '_commit_src', lambda *args, **kw: False)
    assert tdd_mods.commit_src(ctx) == mod.NEXT
    monkeypatch.setattr(tdd_mods, '_commit_src', lambda *args, **kw: True)
    monkeypatch.setattr(tdd_mods.report_mod, 'remove_report', lambda *args: None)
    assert tdd_mods.commit_src(ctx) == mod.PAUSED


def test_sweep_restores_state_on_pause(tmp_path, monkeypatch):
    state = tmp_path / 'f2c_state.json'
    st.save_state(state, {'src/a.f90': st.STATE_TODO})
    ctx = SimpleNamespace(target_dir=tmp_path, state_path=state, args=SimpleNamespace())
    builds = []
    monkeypatch.setattr(sweep, '_build_and_maybe_benchmark',
                        lambda *a: (builds.append(1) and True, 'error', st.STATE_BUILD))
    monkeypatch.setattr(sweep, '_run_baseline_fix', lambda *a: mod.PAUSED)
    assert sweep.sweep_all_cpp_to_build(ctx, restore_state=True) == mod.PAUSED
    assert builds == [1]
    assert st.load_state(state) == {'src/a.f90': st.STATE_TODO}


def test_nested_tdd_pause_preserves_repair_context(tmp_path, monkeypatch):
    control = pause.PauseControl(tmp_path)
    ctx = SimpleNamespace(pause=control, args=SimpleNamespace(mode='release'),
                          key='src/a.f90', stem='a', baseline=False,
                          fail_status=st.STATE_BUILD, et_entry_id='gap_a')

    def run_child(c):
        control.request()
        return mod.PAUSE_EXIT_CODE

    monkeypatch.setattr(et, '_run_tdd', run_child)
    monkeypatch.setattr(et, 'git_head', lambda root: 'fix-commit')
    assert et.et_tdd(ctx) == mod.PAUSED
    assert control.read_repair().entry_id == 'gap_a'
    assert control.read_repair().head == 'fix-commit'


@pytest.mark.parametrize('status,code', [
    ('PAUSED', mod.PAUSE_EXIT_CODE),
    ('FAILED', mod.AGENT_EXIT_CODE),
])
def test_stop_cli_signals_temporal_and_resume_maps_exit_code(
        tmp_path, monkeypatch, status, code):
    import edd_loop
    import orch.client as client_mod
    from orch.edd_types import EddWorkflowResult

    log_file = tmp_path / 'edd_loop.log'
    log_file.write_text('existing log\n')
    cfg_file = tmp_path / 'demo.json'
    cfg_file.write_text('{}', encoding='utf-8')
    signaled: list[tuple[str, str]] = []

    async def _fake_connect(*a, **k):
        return object()

    async def _fake_list_running(*a, **k):
        return ['alforce-edd-demo-1']

    async def _fake_signal_stop(client, wf_id, *, reason=''):
        signaled.append((wf_id, reason))

    class _FakeHandle:
        async def result(self):
            return EddWorkflowResult(status=status, exit_code=code)

    async def _fake_start(*a, **k):
        return _FakeHandle()

    monkeypatch.setattr(edd_loop.config, 'resolve_corpus_config_path', lambda p: cfg_file)
    monkeypatch.setattr(edd_loop.config, 'load_config',
                        lambda *a, **k: {'target_dir': tmp_path})
    monkeypatch.setattr(edd_loop, 'list_agent_names', lambda: ['claude'])
    monkeypatch.setattr(client_mod, 'connect_client', _fake_connect)
    monkeypatch.setattr(client_mod, 'list_running_workflows', _fake_list_running)
    monkeypatch.setattr(client_mod, 'signal_stop', _fake_signal_stop)
    monkeypatch.setattr(client_mod, 'start_workflow', _fake_start)

    monkeypatch.setattr(sys, 'argv', ['edd_loop.py', 'stop'])
    with pytest.raises(SystemExit) as stop_exc:
        edd_loop.main()
    assert stop_exc.value.code == 0
    assert log_file.read_text() == 'existing log\n'
    assert signaled == [('alforce-edd-demo-1', 'edd_loop stop')]
    # Production CLI no longer writes file-based stop flags.
    assert not pause.PauseControl(tmp_path).requested()

    monkeypatch.setattr(sys, 'argv', ['edd_loop.py', 'resume'])
    with pytest.raises(SystemExit) as exc:
        edd_loop.main()
    assert exc.value.code == code
