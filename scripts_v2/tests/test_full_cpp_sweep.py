"""Unit tests for the full-cpp sweep (scripts_v2/full_cpp_sweep.py).

The sweep's core helpers are exercised with a fake context/builder; the
real build + agent fix flow is out of scope for unit tests (covered by
the existing fix-flow tests and manual runs).
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import state as st  # noqa: E402

import full_cpp_sweep as sweep  # noqa: E402


# ── _set_all_pass ─────────────────────────────────────────────
def test_set_all_pass_backs_up_and_forces_pass(tmp_path):
    state_file = tmp_path / 'f2c_state.json'
    st.save_state(state_file, {'a': 'DIFF', 'b': 'PASS', 'c': 'WIP'})

    class Ctx:
        state_path = state_file
        target_dir = tmp_path

    out = sweep._set_all_pass(Ctx())
    assert out == {'a': 'PASS', 'b': 'PASS', 'c': 'PASS'}
    # backup exists and holds the original
    backup = tmp_path / sweep.BACKUP_SUFFIX
    assert backup.exists()
    assert {k: v for k, v in
            st.load_state(backup).items()} == {'a': 'DIFF', 'b': 'PASS',
                                               'c': 'WIP'}


def test_set_all_pass_without_existing_state(tmp_path):
    class Ctx:
        state_path = tmp_path / 'missing.json'
        target_dir = tmp_path

    assert sweep._set_all_pass(Ctx()) == {}  # nothing to force


# ── _load_or_init_state ───────────────────────────────────────
def test_load_or_init_state_missing(tmp_path):
    class Ctx:
        state_path = tmp_path / 'missing.json'

    assert sweep._load_or_init_state(Ctx()) == {}


# ── _build_all_cpp ────────────────────────────────────────────
def test_build_all_cpp_delegates_mixed_build(tmp_path):
    calls = {}

    class Builder:
        def _build_mixed(self, build_dir, state, jobs, fflags, cxxflags,
                         clean=False, incremental=False,
                         cpp_candidates_dir=None):
            calls['state'] = state
            calls['build_dir'] = build_dir
            return True, 'built ok'

    class Args:
        jobs = 4

    class Ctx:
        builder = Builder()
        build_curr = tmp_path
        cpp_candidates = tmp_path / 'cpp_candidates'
        incr = True
        args = Args()
        fflags = ['-O0']
        cxxflags = ['-std=c++17']

    ok, out = sweep._build_all_cpp(Ctx(), {'a': 'PASS'})
    assert ok and out == 'built ok'
    assert calls['state'] == {'stem_status': {'a': 'PASS'}}


# ── _run_baseline_fix ─────────────────────────────────────────
def test_run_baseline_fix_sets_baseline_ctx_and_runs_flow(
        tmp_path, monkeypatch):
    seen = {}

    def fake_run_flow(ctx, flow):
        seen['key'] = ctx.key
        seen['baseline'] = ctx.baseline
        seen['stem'] = ctx.stem
        seen['fail_status'] = ctx.fail_status
        seen['log_exists'] = ctx.log_path.exists()
        seen['err_lines'] = ctx.fail_details
        ctx.fix_outcome = 'done'  # the real flow sets this in stem_keep_wip
        return 'next'  # fix flow completes → outcome 'done'

    monkeypatch.setattr(sweep, 'run_flow', fake_run_flow)
    monkeypatch.setattr(sweep.error_to_test_mods, 'fix_flow',
                        lambda ctx: [])

    class Ctx:
        def __init__(self):
            self.target_dir = tmp_path
            self.log_dir = tmp_path / 'f2c_log'
            self.state_path = tmp_path / 'f2c_state.json'
            self.stem_status = {'a': 'PASS'}
            self.fix_attempts = {}

        def save(self):
            pass

    ctx = Ctx()
    out = "x.cpp:12:5: error: boom\ngarbage line\n"
    outcome = sweep._run_baseline_fix(ctx, out)
    assert outcome == 'done'
    assert seen['key'] == st.BASELINE_KEY
    assert seen['baseline'] is True
    assert seen['stem'] == 'baseline'
    assert seen['fail_status'] == st.STATE_BUILD
    assert seen['log_exists'] is True
    assert 'boom' in seen['err_lines']
    # virtual baseline key never persisted
    assert st.BASELINE_KEY not in ctx.stem_status


def test_run_baseline_fix_abort_maps_to_giveup(tmp_path, monkeypatch):
    def abort_flow(ctx, flow):
        return 'abort'

    monkeypatch.setattr(sweep, 'run_flow', abort_flow)
    monkeypatch.setattr(sweep.error_to_test_mods, 'fix_flow',
                        lambda ctx: [])

    class Ctx:
        def __init__(self):
            self.target_dir = tmp_path
            self.log_dir = tmp_path / 'f2c_log'
            self.state_path = tmp_path / 'f2c_state.json'
            self.stem_status = {}
            self.fix_attempts = {}

        def save(self):
            pass

    outcome = sweep._run_baseline_fix(Ctx(), 'error: nope\n')
    assert outcome == 'giveup'


# ── main flow orchestration (fake builder, no agent) ──────────
def test_main_success_first_build(tmp_path, monkeypatch):
    """Build succeeds on round 1 → exit 0, no fix flow invoked."""
    monkeypatch.setattr(sys, 'argv', ['full_cpp_sweep.py', '-c', 'x.json'])
    monkeypatch.setattr(sweep.config, 'load_config',
                        lambda p: {'target_dir': str(tmp_path),
                                   'jobs': 2})
    monkeypatch.setattr(sweep, 'list_agent_names', lambda: ['a'])
    monkeypatch.setattr(sweep.log, 'install_tee', lambda p: None)
    monkeypatch.setattr(sweep.log, 'reset_ts', lambda: None)

    calls = {'build': 0, 'fix': 0}

    class FakeCtx:
        def __init__(self):
            self.build_curr = tmp_path / 'curr'
            self.state_path = tmp_path / 'f2c_state.json'
            self.target_dir = tmp_path
            self.cpp_candidates = tmp_path / 'cpp_candidates'
            self.log_dir = tmp_path / 'f2c_log'
            self.stem_status = {'a': 'PASS'}
            self.fix_attempts = {}
            self.args = type('A', (), {'jobs': 2})()
            self.incr = True

    monkeypatch.setattr(sweep, 'EddContext', lambda cfg, args: FakeCtx())

    def fake_build(ctx, ss):
        calls['build'] += 1
        return True, 'ok'

    monkeypatch.setattr(sweep, '_build_all_cpp', fake_build)
    monkeypatch.setattr(sweep, '_run_baseline_fix',
                        lambda ctx, out: calls.__setitem__('fix',
                                                           calls['fix'] + 1))
    monkeypatch.setattr(sweep, '_load_or_init_state',
                        lambda ctx: {'a': 'PASS'})

    rc = sweep.main()
    assert rc == 0
    assert calls['build'] == 1
    assert calls['fix'] == 0


def test_main_fix_loop_until_build_passes(tmp_path, monkeypatch):
    """Build fails twice (fixed by sweep), succeeds on round 3."""
    monkeypatch.setattr(sys, 'argv', ['full_cpp_sweep.py', '-c', 'x.json'])
    monkeypatch.setattr(sweep, 'list_agent_names', lambda: ['a'])
    monkeypatch.setattr(sweep.config, 'load_config',
                        lambda p: {'target_dir': str(tmp_path), 'jobs': 2})
    monkeypatch.setattr(sweep.log, 'install_tee', lambda p: None)
    monkeypatch.setattr(sweep.log, 'reset_ts', lambda: None)

    class FakeArgs:
        config = 'c.json'
        all_pass = False
        build_dir = None
        max_iterations = 10
        agent = 'a'
        jobs = 2
        mode = 'debug'

    class FakeCtx:
        def __init__(self):
            self.build_curr = tmp_path / 'curr'
            self.state_path = tmp_path / 'f2c_state.json'
            self.target_dir = tmp_path
            self.cpp_candidates = tmp_path / 'cpp_candidates'
            self.log_dir = tmp_path / 'f2c_log'
            self.stem_status = {'a': 'PASS'}
            self.fix_attempts = {}
            self.args = FakeArgs()
            self.incr = True
            self.use_latest = False
            self.cfg = {'target_dir': str(tmp_path)}
            self.builder = None
            self.fflags = []
            self.cxxflags = []
            self.strategy = 'overwrite'
            self.fix = False
            self.advance = None
            self.keep_going = False

        def save(self):
            pass

    build_n = {'n': 0}

    def fake_build(ctx, ss):
        build_n['n'] += 1
        return (False, 'err') if build_n['n'] < 3 else (True, 'ok')

    sweep._build_all_cpp = fake_build
    sweep._run_baseline_fix = lambda ctx, out: 'done'
    sweep._load_or_init_state = lambda ctx: {'a': 'PASS'}

    # patch main's ctx creation
    orig_edd = sweep.EddContext
    sweep.EddContext = lambda cfg, args: FakeCtx()
    try:
        rc = sweep.main()
    finally:
        sweep.EddContext = orig_edd
    assert rc == 0
