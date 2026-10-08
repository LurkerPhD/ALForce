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


def test_set_all_pass_keeps_the_original_anchor_across_rounds(tmp_path):
    """The pre-sweep table is the restore anchor, passed in each round.

    From round 2 on the on-disk table IS the all-PASS working table, so a
    round that re-read it as the anchor would back up its own lie and make
    the restore reinstate every-stem-PASS (a caller that continues — the EDD
    loop's state load, find_bad_apples' suspect selection — would then do
    nothing at all)."""
    state_file = tmp_path / 'f2c_state.json'
    st.save_state(state_file, {'a': 'DIFF', 'b': 'PASS'})
    pre_sweep = st.load_state(state_file)

    class Ctx:
        state_path = state_file
        target_dir = tmp_path

    sweep._set_all_pass(Ctx(), pre_sweep)     # round 1
    assert st.load_state(state_file) == {'a': 'PASS', 'b': 'PASS'}
    sweep._set_all_pass(Ctx(), pre_sweep)     # round 2: disk is all-PASS now
    assert st.load_state(tmp_path / sweep.BACKUP_SUFFIX) == \
        {'a': 'DIFF', 'b': 'PASS'}, "the anchor must survive round 2"


# ── _load_or_init_state ───────────────────────────────────────
def test_load_or_init_state_missing(tmp_path):
    class Ctx:
        state_path = tmp_path / 'missing.json'

    assert sweep._load_or_init_state(Ctx()) == {}


# ── _build_all_cpp ────────────────────────────────────────────
def _ready_candidates(tmp_path):
    """Make a fake ctx's cpp_candidates exist with pipeline output."""
    d = tmp_path / 'cpp_candidates'
    d.mkdir(parents=True, exist_ok=True)
    (d / '_pipeline_done').touch()
    return d


def test_build_all_cpp_delegates_mixed_build(tmp_path):
    calls = {}
    _ready_candidates(tmp_path)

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


def test_build_all_cpp_reconciles_before_build(tmp_path, monkeypatch):
    """Every build attempt reconciles cpp_candidates staleness first,
    so a stale .cpp (src/ newer than cpp_candidates) is purged and
    reconverted before the build consumes it."""
    calls = []
    _ready_candidates(tmp_path)

    class Builder:
        def _build_mixed(self, *a, **k):
            calls.append('build')
            return True, 'ok'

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

    def fake_reconcile(ctx):
        calls.append('reconcile')
        return False

    monkeypatch.setattr(sweep.reconcile, 'ensure_current', fake_reconcile)
    ok, out = sweep._build_all_cpp(Ctx(), {'a': 'PASS'})
    assert ok and out == 'ok'
    assert calls == ['reconcile', 'build']


def test_build_all_cpp_converts_when_candidates_missing(tmp_path, monkeypatch):
    """cpp_candidates missing → ensure_current runs (it self-triggers the
    f2c conversion for missing/stale output) before the build, so a fresh
    target never silently builds every stem as Fortran."""
    calls = []
    assert not (tmp_path / 'cpp_candidates').exists()

    class Builder:
        def _build_mixed(self, *a, **k):
            calls.append('build')
            return True, 'ok'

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

    monkeypatch.setattr(sweep.reconcile, 'ensure_current',
                        lambda ctx: calls.append('reconcile') or True)
    ok, out = sweep._build_all_cpp(Ctx(), {'a': 'PASS'})
    assert ok and out == 'ok'
    assert calls == ['reconcile', 'build']


def test_build_all_cpp_converts_when_candidates_empty(tmp_path, monkeypatch):
    """cpp_candidates exists but has no output (no .cpp, no sentinel —
    e.g. an interrupted reconvert) → ensure_current runs the conversion
    before build."""
    calls = []
    (tmp_path / 'cpp_candidates').mkdir()

    class Builder:
        def _build_mixed(self, *a, **k):
            calls.append('build')
            return True, 'ok'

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

    monkeypatch.setattr(sweep.reconcile, 'ensure_current',
                        lambda ctx: calls.append('reconcile') or True)
    ok, out = sweep._build_all_cpp(Ctx(), {'a': 'PASS'})
    assert ok and out == 'ok'
    assert calls == ['reconcile', 'build']


def test_build_all_cpp_skips_convert_when_candidates_ready(tmp_path,
                                                          monkeypatch):
    """cpp_candidates with pipeline output (sentinel present) → no f2c
    conversion, straight to reconcile + build."""
    calls = []
    _ready_candidates(tmp_path)

    class Builder:
        def _build_mixed(self, *a, **k):
            calls.append('build')
            return True, 'ok'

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

    monkeypatch.setattr(sweep.reconcile, 'ensure_current',
                        lambda ctx: calls.append('reconcile') or True)
    ok, out = sweep._build_all_cpp(Ctx(), {'a': 'PASS'})
    assert ok and out == 'ok'
    assert calls == ['reconcile', 'build']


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

    outcome = sweep._run_baseline_fix(Ctx(), 'error: nope\n',
                                      st.STATE_BUILD)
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

    monkeypatch.setattr(sweep, '_build_and_maybe_benchmark',
                        lambda ctx, ss, benchmark=None:
                        (calls.__setitem__('build', calls['build'] + 1)
                         or (True, 'ok', '')))
    monkeypatch.setattr(sweep, '_run_baseline_fix',
                        lambda ctx, out, fail_status: calls.__setitem__(
                            'fix', calls['fix'] + 1))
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
        benchmark = False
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

    def fake_build_bench(ctx, ss, benchmark=None):
        build_n['n'] += 1
        if build_n['n'] < 3:
            # A DIFFERENT error each round: the sweep's no-progress guard
            # ends a round that leaves the build failing with the same
            # signature, and a fix that repairs a root cause changes what
            # the compiler reports (the real sweep holds one budget-less
            # loop and is stopped by progress, not by a round count).
            return False, f'x{build_n["n"]}.cpp:1: error: boom', st.STATE_BUILD
        return True, 'ok', ''

    monkeypatch.setattr(sweep, '_build_and_maybe_benchmark', fake_build_bench)
    monkeypatch.setattr(sweep, '_run_baseline_fix',
                        lambda ctx, out, fail_status: 'done')
    monkeypatch.setattr(sweep, '_load_or_init_state',
                        lambda ctx: {'a': 'PASS'})

    monkeypatch.setattr(sweep, 'EddContext', lambda cfg, args: FakeCtx())
    rc = sweep.main()
    assert rc == 0


# ── _build_and_maybe_benchmark (--benchmark option) ───────────
def test_build_ok_without_benchmark_no_fix(tmp_path):
    """Default: build success ends the sweep — no benchmark, ok=True."""
    class Args:
        benchmark = False
        jobs = 2

    class Builder:
        def _build_mixed(self, *a, **k):
            return True, 'built'

    class Ctx:
        builder = Builder()
        build_curr = tmp_path
        args = Args()
        cfg = {}
        incr = True
        cpp_candidates = tmp_path / 'cpp_candidates'
        fflags = []
        cxxflags = []

    _ready_candidates(tmp_path)
    ok, out, status = sweep._build_and_maybe_benchmark(Ctx(), {'a': 'PASS'})
    assert ok and status == ''


def test_benchmark_pass_is_success(tmp_path, monkeypatch):
    """--benchmark: build ok + suite clean → ok=True."""
    class Args:
        benchmark = True
        jobs = 2

    class Builder:
        BINARY_NAME = 'nastran'

        def _build_mixed(self, *a, **k):
            return True, 'built'

    class Ctx:
        builder = Builder()
        build_curr = tmp_path
        args = Args()
        cfg = {}
        origin_dir = tmp_path / 'origin'
        incr = True
        cpp_candidates = tmp_path / 'cpp_candidates'
        fflags = []
        cxxflags = []

    monkeypatch.setattr(sweep.bench, 'run_benchmark_suite',
                        lambda *a, **k: ('PASS: 129', True))
    _ready_candidates(tmp_path)
    ok, out, status = sweep._build_and_maybe_benchmark(Ctx(), {'a': 'PASS'})
    assert ok and status == ''


def test_benchmark_diff_triggers_fix(tmp_path, monkeypatch):
    """--benchmark: suite has DIFF → ok=False, status=DIFF, fix flow."""
    class Args:
        benchmark = True
        jobs = 2

    class Builder:
        BINARY_NAME = 'nastran'

        def _build_mixed(self, *a, **k):
            return True, 'built'

    class Ctx:
        builder = Builder()
        build_curr = tmp_path
        args = Args()
        cfg = {}
        origin_dir = tmp_path / 'origin'
        incr = True
        cpp_candidates = tmp_path / 'cpp_candidates'
        fflags = []
        cxxflags = []

    monkeypatch.setattr(sweep.bench, 'run_benchmark_suite',
                        lambda *a, **k: ('PASS: 120\nFAIL some_test\n', False))
    _ready_candidates(tmp_path)
    ok, out, status = sweep._build_and_maybe_benchmark(Ctx(), {'a': 'PASS'})
    assert not ok
    assert status == st.STATE_DIFF


def test_benchmark_crash_triggers_fix(tmp_path, monkeypatch):
    class Args:
        benchmark = True
        jobs = 2

    class Builder:
        BINARY_NAME = 'nastran'

        def _build_mixed(self, *a, **k):
            return True, 'built'

    class Ctx:
        builder = Builder()
        build_curr = tmp_path
        args = Args()
        cfg = {}
        origin_dir = tmp_path / 'origin'
        incr = True
        cpp_candidates = tmp_path / 'cpp_candidates'
        fflags = []
        cxxflags = []

    monkeypatch.setattr(sweep.bench, 'run_benchmark_suite',
                        lambda *a, **k: ('CRASHED(3)\n', False))
    _ready_candidates(tmp_path)
    ok, out, status = sweep._build_and_maybe_benchmark(Ctx(), {'a': 'PASS'})
    assert not ok
    assert status == st.STATE_CRASHED


def test_build_fail_with_benchmark_is_build_fail(tmp_path, monkeypatch):
    """Compile failure takes precedence — no benchmark run, status=BUILD."""
    class Args:
        benchmark = True
        jobs = 2

    class Builder:
        def _build_mixed(self, *a, **k):
            return False, 'x.cpp:1: error: boom'

    class Ctx:
        builder = Builder()
        build_curr = tmp_path
        args = Args()
        cfg = {}
        incr = True
        cpp_candidates = tmp_path / 'cpp_candidates'
        fflags = []
        cxxflags = []

    ran = {'n': 0}
    monkeypatch.setattr(sweep.bench, 'run_benchmark_suite',
                        lambda *a, **k: ran.__setitem__('n', 1) or ('', True))
    _ready_candidates(tmp_path)
    ok, out, status = sweep._build_and_maybe_benchmark(Ctx(), {'a': 'PASS'})
    assert not ok
    assert status == st.STATE_BUILD
    assert ran['n'] == 0  # benchmark never ran


def test_run_baseline_fix_benchmark_fail_status_propagates(tmp_path,
                                                          monkeypatch):
    """--benchmark fail passes DIFF as fail_status to the fix flow."""
    seen = {}

    def fake_run_flow(ctx, flow):
        seen['fail_status'] = ctx.fail_status
        ctx.fix_outcome = 'done'
        return 'next'

    monkeypatch.setattr(sweep, 'run_flow', fake_run_flow)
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

    outcome = sweep._run_baseline_fix(Ctx(), 'FAIL t\n', st.STATE_DIFF)
    assert outcome == 'done'
    assert seen['fail_status'] == st.STATE_DIFF
