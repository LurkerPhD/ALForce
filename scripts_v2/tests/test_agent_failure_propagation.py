"""Quota-exhaustion propagation across every flow boundary (B2).

A confirmed exhaustion must stop the WHOLE top-level flow with a
recognisable non-zero status.  It must never be turned into a retry, a
'giveup', a skip, or a recorded failure, and it must never re-dispatch the
next stem/batch.  Backends are faked here — no real agent_failure, no real agent.

Run:  python3 -m pytest scripts_v2/tests/test_agent_failure_propagation.py -q
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import full_cpp_sweep as sweep  # noqa: E402
from edd import mod  # noqa: E402
from edd import state as st  # noqa: E402
from edd.config import Tuning  # noqa: E402
from edd.modules import bisect_mods as bm  # noqa: E402
from edd.modules import edd_mods  # noqa: E402
from edd.modules import error_to_test_mods as et  # noqa: E402


def test_agent_failure_signal_is_its_own_terminal_state():
    """Distinct from ABORT (failure) and EXIT (normal stop); the process
    exit code is 75 and collides with nothing else the repo uses."""
    assert mod.AGENT_FAILED not in (mod.NEXT, mod.ABORT, mod.EXIT, mod.RETRY)
    assert mod.AGENT_EXIT_CODE == 75


# ── run_flow propagates the signal untouched ──────────────────
def test_run_flow_stops_on_agent_failure_signal(monkeypatch):
    """A body module returning AGENT_FAILED halts the flow immediately
    (later modules never run) and the signal bubbles out unchanged."""
    ran = []

    @mod.register
    def q_agent_failure(ctx):
        ran.append(mod.AGENT_FAILED)
        return mod.AGENT_FAILED

    @mod.register
    def q_after(ctx):
        ran.append('after')
        return mod.NEXT

    class C:
        pass
    assert mod.run_flow(C(), ['q_agent_failure', 'q_after']) == mod.AGENT_FAILED
    assert ran == [mod.AGENT_FAILED]            # 'after' never ran


# ── et_tdd: nested TDD agent_failure rc is NOT a retry ────────────────
class _EtCtx:
    def __init__(self):
        self.fix_outcome = 'retry'
        self.args = type('A', (), {'agent': None})()


def test_et_tdd_agent_failure_rc_is_not_a_retry(monkeypatch):
    """_run_tdd returning AGENT_EXIT_CODE must map to AGENT_FAILED, not
    the ordinary-nonzero RETRY branch — otherwise the EDD flow re-dispatches
    the same extraction forever against an exhausted account."""
    monkeypatch.setattr(et, '_run_tdd', lambda ctx: mod.AGENT_EXIT_CODE)
    ctx = _EtCtx()
    assert et.et_tdd(ctx) == mod.AGENT_FAILED
    assert ctx.fix_outcome != 'giveup'   # not recorded as a work failure


def test_et_tdd_ordinary_failure_still_retries(monkeypatch):
    """A plain non-zero (not the agent_failure code) keeps the old RETRY contract."""
    monkeypatch.setattr(et, '_run_tdd', lambda ctx: 1)
    ctx = _EtCtx()
    assert et.et_tdd(ctx) == mod.RETRY
    assert ctx.fix_outcome == 'retry'


def test_run_tdd_returns_the_child_exit_code(tmp_path, monkeypatch):
    """``_run_tdd`` must surface the child tdd_loop's exit code verbatim —
    that is the subprocess boundary et_tdd relies on.  A child exiting 75
    comes back as 75 (not folded into 0/1)."""
    from edd import fix as fix_mod
    (tmp_path / 'scripts_v2').mkdir()
    (tmp_path / 'scripts_v2' / 'tdd_loop.py').write_text(
        'import sys\nsys.exit(75)\n', encoding='utf-8')
    monkeypatch.setattr(fix_mod, 'PROJECT_ROOT', tmp_path)
    assert fix_mod._run_tdd(_EtCtx()) == 75


def test_tdd_loop_cli_exits_75_on_agent_failure(monkeypatch):
    """The child CLI itself maps the agent_failure signal to AGENT_EXIT_CODE (75),
    which is what the parent's subprocess boundary reads."""
    import tdd_loop
    import edd.mod as m
    import orch.client as client_mod
    from orch.signals import WorkflowStatus
    from orch.tdd_types import TddWorkflowResult

    class _FakeHandle:
        async def result(self):
            return TddWorkflowResult(
                status=WorkflowStatus.FAILED.value,
                exit_code=m.AGENT_EXIT_CODE,
            )

    async def _fake_connect(*a, **k):
        return object()

    async def _fake_start(*a, **k):
        return _FakeHandle()

    monkeypatch.setattr(sys, 'argv', ['tdd_loop.py'])
    monkeypatch.setattr(client_mod, 'connect_client', _fake_connect)
    monkeypatch.setattr(client_mod, 'start_workflow', _fake_start)
    assert tdd_loop.main() == m.AGENT_EXIT_CODE


# ── edd_mods._run_fix: agent_failure is its own outcome, not giveup ───
class _FixCtx:
    def __init__(self):
        self.key = 'Source/A.f90'
        self.fail_status = st.STATE_DIFF
        self.fix_outcome = 'retry'


def test_run_fix_maps_agent_failure_to_agent_failure_outcome(monkeypatch):
    """_run_fix must record mod.AGENT_FAILED (never 'giveup') and return the signal so
    the caller can stop before advancing."""
    def fake_flow(ctx):
        return ['q_marker']

    monkeypatch.setattr(et, 'fix_flow', fake_flow)
    monkeypatch.setattr(mod, 'run_flow',
                        lambda ctx, flow: mod.AGENT_FAILED)
    ctx = _FixCtx()
    assert edd_mods._run_fix(ctx) == mod.AGENT_FAILED
    assert ctx.fix_outcome == mod.AGENT_FAILED


def test_run_fix_abort_still_gives_up(monkeypatch):
    monkeypatch.setattr(et, 'fix_flow', lambda ctx: ['q_marker'])
    monkeypatch.setattr(mod, 'run_flow', lambda ctx, flow: mod.ABORT)
    ctx = _FixCtx()
    assert edd_mods._run_fix(ctx) == mod.ABORT
    assert ctx.fix_outcome == 'giveup'


# ── full_cpp_sweep: agent_failure stops the sweep, no rebuild ─────────
class _Args:
    benchmark = False


class _Ctx:
    def __init__(self, tmp_path, states):
        self.target_dir = tmp_path
        self.state_path = tmp_path / 'f2c_state.json'
        self.log_dir = tmp_path / 'f2c_log'
        self.cpp_candidates = tmp_path / 'cpp_candidates'
        self.build_curr = tmp_path / 'curr'
        self.args = _Args()
        self.fix = True
        self.tuning = Tuning()
        self.fix_attempts = {}
        self.stem_status = {}
        self.baseline = False
        st.save_state(self.state_path, states)

    def save(self):
        st.save_state(self.state_path, self.stem_status)


def test_sweep_stops_on_agent_failure_without_rebuilding(tmp_path, monkeypatch):
    """A baseline-fix that reports agent_failure must end the sweep with SWEEP_AGENT_FAILED
    after ONE build — no second round, no giveup."""
    ctx = _Ctx(tmp_path, {'Source/A.f90': st.STATE_BUILD})
    builds = []

    def build(ctx_, ss, benchmark=None):
        builds.append(1)
        return False, 'x.cpp:1: error: boom', st.STATE_BUILD

    monkeypatch.setattr(sweep, '_build_and_maybe_benchmark', build)
    monkeypatch.setattr(sweep, '_run_baseline_fix',
                        lambda *a, **k: mod.AGENT_FAILED)
    assert sweep.sweep_all_cpp_to_build(ctx, all_pass=True) == sweep.SWEEP_AGENT_FAILED
    assert len(builds) == 1            # stopped after the first round


def test_edd_build_phase_propagates_agent_failure(monkeypatch):
    monkeypatch.setattr(sweep, 'sweep_all_cpp_to_build', lambda *a, **kw: sweep.SWEEP_AGENT_FAILED)
    ctx = SimpleNamespace(fix=True, tuning=Tuning(), baseline=True)
    assert edd_mods.edd_fix_build_failures(ctx) == mod.AGENT_FAILED
    assert ctx.baseline is False


@pytest.mark.parametrize('failing_phase', ['f2c', 'build'])
def test_bisect_prepare_stops_before_reading_state(monkeypatch, failing_phase):
    calls = []

    def phase(name):
        calls.append(name)
        return mod.AGENT_FAILED if name == failing_phase else mod.NEXT

    monkeypatch.setattr(edd_mods, 'edd_ensure_candidates', lambda ctx: mod.NEXT)
    monkeypatch.setattr(edd_mods, 'edd_fix_f2c_failures', lambda ctx: phase('f2c'))
    monkeypatch.setattr(edd_mods, 'edd_fix_build_failures', lambda ctx: phase('build'))
    assert bm.bisect_prepare(SimpleNamespace(fix=True)) == mod.AGENT_FAILED
    assert calls == (['f2c'] if failing_phase == 'f2c' else ['f2c', 'build'])


def test_sweep_giveup_is_unchanged(tmp_path, monkeypatch):
    ctx = _Ctx(tmp_path, {'Source/A.f90': st.STATE_BUILD})
    monkeypatch.setattr(sweep, '_build_and_maybe_benchmark',
                        lambda c, s, benchmark=None:
                        (False, 'x.cpp:1: error: boom', st.STATE_BUILD))
    monkeypatch.setattr(sweep, '_run_baseline_fix',
                        lambda *a, **k: 'giveup')
    assert sweep.sweep_all_cpp_to_build(ctx, all_pass=True) == sweep.SWEEP_GIVEUP


# ── bisect: agent_failure outcome is not re-queued / re-dispatched ────
def test_bisect_fix_bad_stem_passes_agent_failure_outcome(monkeypatch):
    """``_fix_bad_stem`` returns mod.AGENT_FAILED (not 'giveup') and skips the
    post-fix dependency rebuild when the fix flow reports exhaustion."""
    rebuilt = []

    def fake_flow(ctx):
        return ['q_marker']

    monkeypatch.setattr(et, 'fix_flow', fake_flow)
    monkeypatch.setattr(bm, 'run_flow', lambda ctx, flow: mod.AGENT_FAILED)
    monkeypatch.setattr(edd_mods, 'build_dependency_index',
                        lambda ctx: rebuilt.append(1))

    class C:
        baseline = False
        key = None
        stem = None
        output = ''
        build_ok = True
        fail_details = 'boom'
        fix_outcome = 'retry'
        fix_attempts = {}

        def save(self):
            pass

    assert bm._fix_bad_stem(C(), 'Source/A.f90') == mod.AGENT_FAILED
    assert rebuilt == []               # never rebuilt after a agent_failure stop
