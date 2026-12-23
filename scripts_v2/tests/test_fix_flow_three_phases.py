"""Tests: the ``--fix`` flow is THREE phases — conversion, build, runtime.

The fix flow is divided into:

  ① F2C_FAIL  — ``edd_mods.edd_fix_f2c_failures``: stems the conversion
                could not translate (no ``.cpp``).
  ② BUILD_FAIL — ``edd_mods.edd_fix_build_failures``: the whole tree built
                as C++, repaired by ``full_cpp_sweep.sweep_all_cpp_to_build``.
  ③ runtime   — the per-stem EDD loop / find_bad_apples' bisect.

These tests pin the parts of that division which are easy to lose:

* the phase is gated by ``--fix`` and by BUILD_FAIL being a trigger state,
  exactly like phase ①;
* it sits AFTER the conversion repair and BEFORE the state load, in both
  ``edd_flow`` and ``bisect_prepare`` — the RED LINE being that the table
  the load / suspect selection reads is the caller's REAL conversion state,
  never the all-PASS working table the sweep needs (an all-PASS table on
  disk makes every stem a suspect and the bisection meaningless);
* the sweep is compile-only in this phase (neither ``edd_loop`` nor
  ``find_bad_apples`` has ``--benchmark``), unbudgeted (it runs until the
  tree builds) and ended by a no-progress guard when it cannot build;
* a sweep that gives up or makes no progress STILL hands over to phase ③.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import full_cpp_sweep as sweep  # noqa: E402
from edd import reconcile  # noqa: E402
from edd import state as st  # noqa: E402
from edd.config import Tuning  # noqa: E402
from edd.mod import NEXT  # noqa: E402
from edd.modules import bisect_mods as bm  # noqa: E402
from edd.modules import edd_mods  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class _Args:
    """The slice of an EDD entry point's args the sweep consults.

    ``--benchmark`` is deliberately ABSENT: neither ``edd_loop`` nor
    ``find_bad_apples`` defines it, which is what makes phase ② compile-only
    (``getattr(ctx.args, 'benchmark', False)`` is False).  A future flag
    would have to be added to both entry points, and
    ``test_the_entry_points_have_no_benchmark_flag`` fails if it is.
    """

    def __init__(self):
        self.jobs = 2
        self.fix = False
        self.resume = False
        self.all_cpp = False
        self.target = None
        self.batches = 3


class _Ctx:
    """The slice of EddContext phase ② and the sweep touch."""

    def __init__(self, tmp_path, states, fix=True, trigger=None):
        self.target_dir = tmp_path
        self.state_path = tmp_path / 'f2c_state.json'
        self.log_dir = tmp_path / 'f2c_log'
        self.cpp_candidates = tmp_path / 'cpp_candidates'
        self.build_curr = tmp_path / 'curr'
        self.args = _Args()
        self.fix = fix
        self.tuning = Tuning() if trigger is None else type('T', (), {
            'fix_trigger_states': tuple(trigger),
            'max_fix_attempts': Tuning().max_fix_attempts})()
        self.fix_attempts = {}
        self.stem_status = {}
        self.baseline = False
        st.save_state(self.state_path, states)

    def save(self):
        st.save_state(self.state_path, self.stem_status)


def _fail_same(calls=None):
    """A build stand-in that always fails with the SAME error signature."""
    def build(ctx, ss, benchmark=None):
        if calls is not None:
            calls.append('build')
        return False, 'x.cpp:1: error: identical boom', st.STATE_BUILD
    return build


# ── (a) the gate ──────────────────────────────────────────────
def test_without_fix_the_build_phase_is_a_no_op(tmp_path, monkeypatch):
    """A read-only run (no ``--fix``) must not build, convert or repair —
    the same gate ``edd_fix_f2c_failures`` honours."""
    ctx = _Ctx(tmp_path, {'Source/A.f90': st.STATE_PASS}, fix=False)
    called = []
    monkeypatch.setattr(sweep, 'sweep_all_cpp_to_build',
                        lambda *a, **k: called.append('sweep') or sweep.SWEEP_PASS)

    assert edd_mods.edd_fix_build_failures(ctx) == NEXT
    assert called == []
    assert st.load_state(ctx.state_path) == {'Source/A.f90': st.STATE_PASS}


def test_build_fail_removed_from_trigger_states_disables_phase_two(
        tmp_path, monkeypatch):
    """The trigger set is config.json's ``edd.fix_trigger_states`` — the same
    list the per-stem fix reads: dropping BUILD_FAIL stops the whole-tree
    build repair."""
    ctx = _Ctx(tmp_path, {'Source/A.f90': st.STATE_PASS}, fix=True,
               trigger=('CRASHED', 'DIFF', 'F2C_FAIL', 'SLOW', 'TIMEOUT'))
    called = []
    monkeypatch.setattr(sweep, 'sweep_all_cpp_to_build',
                        lambda *a, **k: called.append('sweep') or sweep.SWEEP_PASS)

    assert edd_mods.edd_fix_build_failures(ctx) == NEXT
    assert called == []


def test_build_fail_is_in_the_default_trigger_states():
    assert st.STATE_BUILD in Tuning().fix_trigger_states


# ── (b) the order in edd_flow ─────────────────────────────────
def test_the_flow_runs_build_repair_after_conversion_before_state_load():
    """① → ② → state load → ③.  Phase ② needs every stem the conversion
    could produce to have a .cpp (a missing one fails at CMake configure),
    and the state load must see the table phase ② restored."""
    order = [s for s in edd_mods.edd_flow(None) if isinstance(s, str)]
    assert order.index('edd_fix_f2c_failures') < \
        order.index('edd_fix_build_failures')
    assert order.index('edd_fix_build_failures') < \
        order.index('edd_load_state')
    # ...and the per-stem loop (phase ③) comes after the state load.
    assert order.index('edd_load_state') < order.index('edd_summary')


# ── (c) RED LINE: what the following phase reads ──────────────
class _BisectCtx(_Ctx):
    """``bisect_prepare``'s full slice, mirroring its own test fixture."""

    def __init__(self, tmp_path, states):
        super().__init__(tmp_path, states)
        self.cfg = {'sources': [], 'source_to_dir': {},
                    'tree_roots': [tmp_path], 'file_flags': {}}
        self.stem_line_counts = {}
        self.pass_wip_set = lambda: {k for k, v in self.stem_status.items()
                                     if v in (st.STATE_PASS, st.STATE_WIP)}
        self.cpp_candidates.mkdir(exist_ok=True)
        (self.cpp_candidates / 'placeholder.cpp').write_text('int x;')


def _spy_loads(monkeypatch, state_path):
    """Record every table ``st.load_state`` returns for *state_path*."""
    seen = []
    real = st.load_state

    def spy(path):
        table = real(path)
        if Path(path) == Path(state_path):
            seen.append(dict(table))
        return table

    monkeypatch.setattr(st, 'load_state', spy)
    return seen


def _run_bisect_prepare(ctx, monkeypatch):
    monkeypatch.setattr(edd_mods, 'edd_ensure_candidates', lambda c: NEXT)
    monkeypatch.setattr(reconcile, 'ensure_current', lambda c, **kw: False)
    monkeypatch.setattr(bm, '_publish_web', lambda c: None)
    return bm.bisect_prepare(ctx)


def test_red_line_bisect_prepare_reads_the_real_table(tmp_path, monkeypatch):
    """RED LINE: after phase ②, the table ``bisect_prepare`` loads is the
    real conversion state — not the all-PASS working table the sweep builds
    from.  An all-PASS table here makes every stem a suspect (the default
    ``--target PASS``) and the whole bisection meaningless.

    The build never goes green (it always fails with the same error), so the
    sweep ends by the no-progress guard with its all-PASS table on disk —
    which is the worst case for the red line.
    """
    initial = {'Source/A.f90': st.STATE_PASS, 'Source/B.f90': st.STATE_TODO}
    ctx = _BisectCtx(tmp_path, initial)
    monkeypatch.setattr(sweep, '_build_and_maybe_benchmark', _fail_same())
    monkeypatch.setattr(sweep, '_run_baseline_fix',
                        lambda c, out, status: 'retry')
    loads = _spy_loads(monkeypatch, ctx.state_path)

    assert _run_bisect_prepare(ctx, monkeypatch) == NEXT

    # The LAST table loaded from the state file is the one bisect's suspect
    # selection works from.
    assert loads[-1] == initial
    assert loads[-1] != {k: st.STATE_PASS for k in initial}
    # ...and the suspects are therefore the real target set, not everything.
    assert ctx.suspect == ['Source/A.f90']


def test_red_line_control_the_all_pass_table_is_what_would_break_it(
        tmp_path, monkeypatch):
    """NEGATIVE CONTROL for the test above: with the restore disabled — the
    defect the red line guards against — the table bisect loads IS all-PASS
    and every stem becomes a suspect.  This is what makes the assertion in
    ``test_red_line_bisect_prepare_reads_the_real_table`` a real check and
    not one that cannot fail."""
    initial = {'Source/A.f90': st.STATE_PASS, 'Source/B.f90': st.STATE_TODO}
    ctx = _BisectCtx(tmp_path, initial)
    monkeypatch.setattr(sweep, '_build_and_maybe_benchmark', _fail_same())
    monkeypatch.setattr(sweep, '_run_baseline_fix',
                        lambda c, out, status: 'retry')
    monkeypatch.setattr(sweep, '_restore_state', lambda c: False)  # the bug
    loads = _spy_loads(monkeypatch, ctx.state_path)

    assert _run_bisect_prepare(ctx, monkeypatch) == NEXT

    assert loads[-1] == {k: st.STATE_PASS for k in initial}
    assert ctx.suspect == ['Source/A.f90', 'Source/B.f90']


# ── (d) restore on an exception out of the build ──────────────
def test_an_exception_in_the_build_phase_still_restores_the_state(
        tmp_path, monkeypatch):
    """The restore is in a ``finally``: a crash inside the build (or the
    agent) must not leave the caller's conversion table replaced by the
    all-PASS working table."""
    initial = {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO}
    ctx = _Ctx(tmp_path, initial)

    def boom(c, ss, benchmark=None):
        raise RuntimeError('build exploded')

    monkeypatch.setattr(sweep, '_build_and_maybe_benchmark', boom)

    with pytest.raises(RuntimeError, match='build exploded'):
        sweep.sweep_all_cpp_to_build(ctx, all_pass=True, restore_state=True)

    assert st.load_state(ctx.state_path) == initial


# ── (e) per-round cleanup of the previous round's residue ─────
def test_each_round_cleans_the_previous_rounds_residue(tmp_path, monkeypatch):
    """The residue a round inherits — the previous round's backup and the
    previous round's baseline.log — is deleted at the START of the round,
    before ``_set_all_pass`` rewrites the backup and before the build."""
    ctx = _Ctx(tmp_path, {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO})
    # Residue an earlier, aborted run left behind.
    (ctx.target_dir / sweep.BACKUP_SUFFIX).write_text(
        json.dumps({'stem_status': {'ghost.f': 'PASS'}, 'updated': 'x'}))
    ctx.log_dir.mkdir()
    (ctx.log_dir / 'baseline.log').write_text('STALE output, previous round')

    seen = []
    n = {'i': 0}

    def fake_build(ctx_, ss, benchmark=None):
        n['i'] += 1
        seen.append({
            'backup': st.load_state(ctx_.target_dir / sweep.BACKUP_SUFFIX),
            'log': (ctx_.log_dir / 'baseline.log').exists(),
        })
        # A DIFFERENT error each round: this test is about the cleanup, not
        # about the no-progress guard.
        return False, f'x{n["i"]}.cpp:1: error: boom', st.STATE_BUILD

    def fake_fix(c, output, fail_status):
        # The real fix flow writes this file every round; the stub does too,
        # so round 2 has something to clean.
        c.log_dir.mkdir(parents=True, exist_ok=True)
        (c.log_dir / 'baseline.log').write_text(output)
        return 'retry'

    monkeypatch.setattr(sweep, '_build_and_maybe_benchmark', fake_build)
    monkeypatch.setattr(sweep, '_run_baseline_fix', fake_fix)

    outcome = sweep.sweep_all_cpp_to_build(ctx, max_iterations=2)

    assert outcome == sweep.SWEEP_EXHAUSTED
    assert n['i'] == 2
    for round_seen in seen:
        # The stale backup is gone and this round's own anchor was written.
        assert round_seen['backup'] == {'a.f': st.STATE_PASS,
                                        'b.f': st.STATE_TODO}
        # The previous round's log was deleted (round 2's fake fix wrote one
        # at the end of round 1).
        assert round_seen['log'] is False


# ── (f) the CLI's contract is unchanged ───────────────────────
@pytest.mark.parametrize('verdict,rc', [
    (sweep.SWEEP_PASS, 0),
    (sweep.SWEEP_GIVEUP, 1),
    (sweep.SWEEP_EXHAUSTED, 1),
    (sweep.SWEEP_NO_PROGRESS, 1),
    (sweep.SWEEP_EMPTY, 1),
])
def test_main_maps_verdicts_to_exit_codes(tmp_path, monkeypatch, verdict, rc):
    """``main`` is a thin wrapper: SWEEP_PASS is exit 0, everything else 1."""
    monkeypatch.setattr(sys, 'argv', ['full_cpp_sweep.py', '-c', 'x.json'])
    monkeypatch.setattr(sweep.config, 'load_config',
                        lambda p: {'target_dir': str(tmp_path)})
    monkeypatch.setattr(sweep.log, 'install_tee', lambda p: None)
    monkeypatch.setattr(sweep.log, 'reset_ts', lambda: None)
    monkeypatch.setattr(sweep, 'EddContext', lambda cfg, args: object())
    monkeypatch.setattr(sweep, 'sweep_all_cpp_to_build',
                        lambda *a, **k: verdict)

    assert sweep.main() == rc


def test_the_cli_still_passes_its_own_iteration_budget(tmp_path, monkeypatch):
    """``--max-iterations`` is a CLI switch and stays one: the CLI hands it
    through, while the embedded phase passes no budget at all."""
    seen = {}
    monkeypatch.setattr(sweep, 'sweep_all_cpp_to_build',
                        lambda ctx, **kw: seen.update(kw) or sweep.SWEEP_PASS)
    monkeypatch.setattr(sys, 'argv',
                        ['full_cpp_sweep.py', '-c', 'x.json',
                         '--max-iterations', '7'])
    monkeypatch.setattr(sweep.config, 'load_config',
                        lambda p: {'target_dir': str(tmp_path)})
    monkeypatch.setattr(sweep.log, 'install_tee', lambda p: None)
    monkeypatch.setattr(sweep.log, 'reset_ts', lambda: None)
    monkeypatch.setattr(sweep, 'EddContext', lambda cfg, args: object())

    assert sweep.main() == 0
    assert seen['max_iterations'] == 7


# ── (g) the no-progress guard ─────────────────────────────────
def test_a_build_that_never_changes_stops_the_sweep(tmp_path, monkeypatch):
    """No iteration budget in this phase ⇒ the guard is what makes an
    unfixable compile error terminate: a round that leaves the build failing
    with the SAME signature as the previous round ends the sweep."""
    ctx = _Ctx(tmp_path, {'a.f': st.STATE_PASS})
    calls = []
    monkeypatch.setattr(sweep, '_build_and_maybe_benchmark', _fail_same(calls))
    monkeypatch.setattr(sweep, '_run_baseline_fix',
                        lambda c, out, status: 'retry')

    outcome = sweep.sweep_all_cpp_to_build(ctx, all_pass=True,
                                           restore_state=True)

    assert outcome == sweep.SWEEP_NO_PROGRESS
    assert len(calls) == 2  # round 1 + the round that changed nothing
    assert st.load_state(ctx.state_path) == {'a.f': st.STATE_PASS}


def test_a_round_that_changes_the_error_keeps_going(tmp_path, monkeypatch):
    """The guard keys on PROGRESS, not on a round count: a different error
    (the fix moved the build) continues until the budget runs out."""
    ctx = _Ctx(tmp_path, {'a.f': st.STATE_PASS})
    n = {'i': 0}

    def build(c, ss, benchmark=None):
        n['i'] += 1
        return False, f'x{n["i"]}.cpp:1: error: boom', st.STATE_BUILD

    monkeypatch.setattr(sweep, '_build_and_maybe_benchmark', build)
    monkeypatch.setattr(sweep, '_run_baseline_fix',
                        lambda c, out, status: 'retry')

    assert sweep.sweep_all_cpp_to_build(ctx, max_iterations=3) == \
        sweep.SWEEP_EXHAUSTED
    assert n['i'] == 3


def test_a_sweep_that_cannot_build_hands_over_to_phase_three(
        tmp_path, monkeypatch):
    """② giving up (or making no progress) is NOT an abort: it returns NEXT,
    so ③ can aim an agent at each remaining stem with that stem's own error
    text — exactly as ① hands over the stems it could not convert."""
    ctx = _Ctx(tmp_path, {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO})
    monkeypatch.setattr(sweep, '_build_and_maybe_benchmark', _fail_same())
    monkeypatch.setattr(sweep, '_run_baseline_fix',
                        lambda c, out, status: 'retry')

    assert edd_mods.edd_fix_build_failures(ctx) == NEXT
    # The real conversion table survives the hand-over...
    assert st.load_state(ctx.state_path) == {'a.f': st.STATE_PASS,
                                             'b.f': st.STATE_TODO}
    # ...and the virtual baseline key does not leak into the per-stem phase.
    assert ctx.baseline is False


def test_phase_two_asks_for_no_budget_and_compiles_only(tmp_path, monkeypatch):
    """Unbudgeted and compile-only: the embedded call passes neither
    ``max_iterations`` nor ``benchmark``.  Both matter — a budget would cap a
    repair meant to run to green, and a benchmark would move DIFF/TIMEOUT/
    CRASHED repair out of phase ③."""
    ctx = _Ctx(tmp_path, {'a.f': st.STATE_PASS})
    seen = {}
    monkeypatch.setattr(sweep, 'sweep_all_cpp_to_build',
                        lambda c, **kw: seen.update(kw) or sweep.SWEEP_PASS)

    assert edd_mods.edd_fix_build_failures(ctx) == NEXT
    assert seen == {'all_pass': True, 'restore_state': True}


@pytest.mark.parametrize('name', ['edd_loop.py', 'find_bad_apples.py'])
def test_the_entry_points_have_no_benchmark_flag(name):
    """Structural pin for the compile-only claim above: phase ② writes
    BROAD the build's failures, phase ③ the runtime ones, and the split
    holds only while these entry points define no ``--benchmark``."""
    src = (PROJECT_ROOT / 'scripts_v2' / name).read_text()
    assert '--benchmark' not in src


def test_failure_signature_distinguishes_linker_symbols():
    """Linker symbol lines must differentiate rounds even when both end with collect2."""
    from orch import edd_activities
    r1 = (
        "/tmp/x.o: undefined reference to `foo_'\n"
        "/tmp/x.o: undefined reference to `bar_'\n"
        "collect2: error: ld returned 1 exit status\n"
    )
    r2 = (
        "/tmp/x.o: undefined reference to `bar_'\n"
        "collect2: error: ld returned 1 exit status\n"
    )
    assert sweep._failure_signature(r1, 'BUILD_FAIL') != sweep._failure_signature(r2, 'BUILD_FAIL')
    assert sweep._failure_signature(r1, 'BUILD_FAIL') == sweep._failure_signature(r1, 'BUILD_FAIL')
    assert edd_activities._failure_signature(r1, 'BUILD_FAIL') != (
        edd_activities._failure_signature(r2, 'BUILD_FAIL')
    )

    bare1 = "target A failed\ncollect2: error: ld returned 1 exit status\n"
    bare2 = "target B failed\ncollect2: error: ld returned 1 exit status\n"
    assert sweep._failure_signature(bare1, 'BUILD_FAIL') != sweep._failure_signature(bare2, 'BUILD_FAIL')


def test_failure_signature_is_bounded_on_huge_linker_logs():
    """Multi-MB linker output must produce a compact, deterministic fingerprint."""
    from orch import edd_activities
    line = "/tmp/x.o:(.text+0x{:x}): undefined reference to `sym_{}'\n"
    huge1 = ''.join(line.format(i * 16, i) for i in range(90000))
    huge2 = huge1 + "/tmp/x.o:(.text+0x1): undefined reference to `extra_sym'\n"
    assert len(huge1) > 5_000_000
    status1, detail1 = sweep._failure_signature(huge1, 'BUILD_FAIL')
    status2, detail2 = sweep._failure_signature(huge2, 'BUILD_FAIL')
    assert status1 == 'BUILD_FAIL'
    assert status2 == 'BUILD_FAIL'
    assert len(detail1) < 256
    assert detail1 != detail2
    sig1 = edd_activities._failure_signature(huge1, 'BUILD_FAIL')
    sig2 = edd_activities._failure_signature(huge2, 'BUILD_FAIL')
    assert len(sig1) < 256
    assert sig1 != sig2
    bounded = edd_activities._bound_failure_sig('BUILD_FAIL|' + huge1)
    assert len(bounded) < 256
    assert bounded.startswith('sha256:')
