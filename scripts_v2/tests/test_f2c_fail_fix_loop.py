"""Tests: the whole-corpus conversion's F2C_FAIL stems are cycled through the
fix sub-process (edd --fix).

``edd_ensure_candidates`` (reconcile.ensure_current → f2c.run) marks every
unit that produced no ``.cpp`` as F2C_FAIL.  Nothing downstream consumed that
state: the per-stem fix in ``stem_apply_fail`` is gated on
``ctx.tuning.fix_trigger_states`` (which did not contain F2C_FAIL), and a
``reset`` run then rewrote the whole table to TODO — measured on
016-json-fortran (build_jsonfortran/edd_loop.log): ``Marked 57
pipeline-failed files as F2C_FAIL`` and ``Converted: 4 / 59 files have
.cpp`` followed by ``mode=reset: all 59 stems → TODO``, with no fix flow ever
entered.

``edd_fix_f2c_failures`` closes that gap: after the conversion, each F2C_FAIL
stem goes through the SAME fix sub-flow the per-stem path uses (``_run_fix`` →
``fix_flow`` → error-to-test/tdd → ``edd_reconvert``), carrying the pipeline's
own per-stem error text, looping until no F2C_FAIL stem is left, the attempt
budget is spent, or a round makes no progress.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import f2c as f2c_mod  # noqa: E402
from edd import state as st  # noqa: E402
from edd.config import Tuning  # noqa: E402
from edd.mod import NEXT  # noqa: E402
from edd.modules import edd_mods  # noqa: E402

TRIGGER = ('BUILD_FAIL', 'CRASHED', 'DIFF', 'SLOW', 'TIMEOUT', 'F2C_FAIL')


class _Args:
    def __init__(self, fix=True):
        self.fix = fix
        self.agent = 'dummy'


class _Ctx:
    """Minimal ctx: the fields the conversion-repair module owns."""

    def __init__(self, tmp_path, states, fix=True, trigger=TRIGGER,
                 attempts=None):
        self.state_path = tmp_path / 'f2c_state.json'
        self.cpp_candidates = tmp_path / 'cpp_candidates'
        self.args = _Args(fix=fix)
        self.fix = fix
        self.tuning = Tuning(fix_trigger_states=tuple(trigger))
        self.fix_attempts = dict(attempts or {})
        self.stem_status = {}
        self.calls = []
        st.save_state(self.state_path,
                      {k: st._coerce(v) for k, v in states.items()})

    def save(self):
        st.save_state(self.state_path, self.stem_status)


def _convert(ctx, key):
    """Produce the conversion product a landed repair would leave behind."""
    sub, name = key.split('/', 1)
    cpp = ctx.cpp_candidates / sub / f'{Path(name).stem}.cpp'
    cpp.parent.mkdir(parents=True, exist_ok=True)
    cpp.write_text('// repaired\n')
    return cpp


def _stub_fix(ctx, converting=()):
    """A `_run_fix` stand-in: records the stem and lands a `.cpp` for the
    listed ones.  The F2C phase keeps NO state — the real flow's last step
    writes nothing here — so the stub writes none either; the marks come
    from the post-conversion judgment in `f2c.run`, not from this loop."""
    def run(c):
        c.calls.append(c.key)
        if c.key in converting:
            _convert(c, c.key)
    return run


def _run(ctx, monkeypatch, converting=()):
    monkeypatch.setattr(edd_mods, '_run_fix', _stub_fix(ctx, converting))
    return edd_mods.edd_fix_f2c_failures(ctx)


TWO_FAIL = {'Source/A.f90': st.STATE_F2C_FAIL,
            'Source/B.f90': st.STATE_F2C_FAIL,
            'Source/C.f90': st.STATE_TODO}


# ── the trigger ───────────────────────────────────────────────
def test_f2c_fail_stems_enter_the_fix_flow(tmp_path, monkeypatch):
    """Every stem the conversion left without a .cpp is sent to the fix flow
    — and only those (a TODO stem is not this module's business)."""
    ctx = _Ctx(tmp_path, TWO_FAIL)
    assert _run(ctx, monkeypatch, converting=('Source/A.f90',
                                              'Source/B.f90')) == NEXT
    assert ctx.calls == ['Source/A.f90', 'Source/B.f90']
    state = st.load_state(ctx.state_path)
    # The F2C phase writes NO state: the loop leaves every stem exactly as it
    # found it (the post-conversion judgment in f2c.run marks the corpus).
    assert state['Source/A.f90'] == st.STATE_F2C_FAIL
    assert state['Source/B.f90'] == st.STATE_F2C_FAIL
    assert state['Source/C.f90'] == st.STATE_TODO


def test_unrepaired_stems_stay_f2c_fail(tmp_path, monkeypatch):
    """A fix that does not produce a .cpp must not silently promote the stem:
    it goes back to its terminal F2C_FAIL state."""
    ctx = _Ctx(tmp_path, TWO_FAIL)
    assert _run(ctx, monkeypatch) == NEXT
    state = st.load_state(ctx.state_path)
    assert state['Source/A.f90'] == st.STATE_F2C_FAIL
    assert state['Source/B.f90'] == st.STATE_F2C_FAIL


def test_without_fix_flag_the_state_is_byte_identical(tmp_path, monkeypatch):
    """No --fix → the module is a no-op: it does not even read the state
    table, so a verification run's bytes cannot move."""
    ctx = _Ctx(tmp_path, TWO_FAIL, fix=False)
    before = st.load_state(ctx.state_path)
    assert _run(ctx, monkeypatch) == NEXT
    assert ctx.calls == []
    assert st.load_state(ctx.state_path) == before


def test_f2c_fail_removed_from_trigger_states_disables_the_loop(
        tmp_path, monkeypatch):
    """The gate is config.json's edd.fix_trigger_states, the same list the
    per-stem fix reads: dropping F2C_FAIL stops the loop."""
    ctx = _Ctx(tmp_path, TWO_FAIL, trigger=(
        'BUILD_FAIL', 'CRASHED', 'DIFF', 'SLOW', 'TIMEOUT'))
    assert _run(ctx, monkeypatch) == NEXT
    assert ctx.calls == []


def test_f2c_fail_is_in_the_default_trigger_states():
    assert st.STATE_F2C_FAIL in Tuning().fix_trigger_states


def test_flow_runs_the_repair_after_the_conversion_before_the_state_load():
    """The repair sits between the conversion that marks F2C_FAIL and the
    state load — a `reset` load rewrites the table to TODO, so a loop after
    it would have nothing left to see."""
    order = [s for s in edd_mods.edd_flow(None) if isinstance(s, str)]
    assert order.index('edd_ensure_candidates') < \
        order.index('edd_fix_f2c_failures')
    assert order.index('edd_fix_f2c_failures') < \
        order.index('edd_load_state')


# ── the loop ──────────────────────────────────────────────────
def test_loop_retries_the_stems_a_round_did_not_repair(tmp_path, monkeypatch):
    """Round 1 repairs A only; B gets a second round — the loop is 'until no
    F2C_FAIL remains', not 'one pass over the list'."""
    ctx = _Ctx(tmp_path, TWO_FAIL)

    def run(c):
        c.calls.append(c.key)
        # A converts on the first attempt, B only on its second.
        if c.key == 'Source/A.f90' or c.calls.count('Source/B.f90') >= 2:
            _convert(c, c.key)
        c.stem_status[c.key] = st.STATE_F2C_FAIL
        c.save()
    monkeypatch.setattr(edd_mods, '_run_fix', run)

    assert edd_mods.edd_fix_f2c_failures(ctx) == NEXT
    assert ctx.calls == ['Source/A.f90', 'Source/B.f90', 'Source/B.f90']


def test_loop_stops_when_a_round_makes_no_progress(tmp_path, monkeypatch):
    """A fix that never converts must not burn the budget in a spin: one
    round with no conversion ends the loop."""
    ctx = _Ctx(tmp_path, TWO_FAIL)
    assert _run(ctx, monkeypatch) == NEXT
    assert ctx.calls == ['Source/A.f90', 'Source/B.f90']


def test_exhausted_attempt_budget_is_not_re_tried(tmp_path, monkeypatch):
    """A stem that already spent max_fix_attempts is left alone (the budget
    is the same one the per-stem fix counts)."""
    ctx = _Ctx(tmp_path, TWO_FAIL,
               attempts={'Source/A.f90': Tuning().max_fix_attempts})
    assert _run(ctx, monkeypatch, converting=('Source/B.f90',)) == NEXT
    assert ctx.calls == ['Source/B.f90']


def test_nothing_to_do_when_no_stem_failed_conversion(tmp_path, monkeypatch):
    ctx = _Ctx(tmp_path, {'Source/C.f90': st.STATE_PASS,
                          'Source/D.f90': st.STATE_TODO})
    before = st.load_state(ctx.state_path)
    assert _run(ctx, monkeypatch) == NEXT
    assert ctx.calls == []
    assert st.load_state(ctx.state_path) == before


# ── the error text the agent needs ────────────────────────────
_LOG = """# alforce pipeline log
  [WARN] /p/src/json_kinds.F90: HIR gate: unit 'json_kinds' references variable 'logical_kinds' which resolves to no symbol in the scoped symbol table
  [FAIL] src/json_kinds.cpp — generator error, no .cpp produced
  [WARN] /p/src/json_string_utilities.F90: HIR gate: unit 'decode_rfc6901' references variable 'tilde' which resolves to no symbol in the scoped symbol table
  [FAIL] src/json_string_utilities.cpp — generator error, no .cpp produced
"""


def test_parse_pipeline_errors_pairs_each_failure_with_its_reason(tmp_path):
    log = tmp_path / 'pipeline.log'
    log.write_text(_LOG)
    errors = f2c_mod.parse_pipeline_errors(log)
    assert errors['src/json_kinds'] == (
        "HIR gate: unit 'json_kinds' references variable 'logical_kinds' "
        "which resolves to no symbol in the scoped symbol table")
    assert errors['src/json_string_utilities'].startswith('HIR gate:')
    assert len(errors) == 2


def test_parse_pipeline_errors_does_not_borrow_a_stray_warning(tmp_path):
    """A [WARN] that is not the failed file's own reason (the preprocessor
    prints one per unreadable file) must not be attached to a later [FAIL]
    from a different source."""
    log = tmp_path / 'pipeline.log'
    log.write_text(
        "[WARN] /p/src/other.F90: could not read for format detection\n"
        "[WARN] /p/src/broken.F90: the real reason\n"
        "[FAIL] src/broken.cpp — generator error, no .cpp produced\n")
    errors = f2c_mod.parse_pipeline_errors(log)
    assert errors == {'src/broken': 'the real reason'}


def test_failed_stem_carries_its_own_error_text_into_the_fix_flow(
        tmp_path, monkeypatch):
    ctx = _Ctx(tmp_path, {'src/json_kinds.F90': st.STATE_F2C_FAIL})
    (tmp_path / 'pipeline.log').write_text(_LOG)
    seen = {}

    def run(c):
        seen['fail_details'] = c.fail_details
        seen['fail_status'] = c.fail_status
        seen['stem'] = c.stem
        seen['baseline'] = c.baseline
    monkeypatch.setattr(edd_mods, '_run_fix', run)

    assert edd_mods.edd_fix_f2c_failures(ctx) == NEXT
    assert seen['fail_status'] == st.STATE_F2C_FAIL
    assert seen['fail_details'].startswith('HIR gate:')
    assert 'logical_kinds' in seen['fail_details']
    assert seen['stem'] == 'json_kinds'
    assert seen['baseline'] is False


def test_missing_pipeline_log_is_not_fatal(tmp_path, monkeypatch):
    """No log (a resume run reuses an existing cpp_candidates tree) → the
    stem still enters the fix flow, just without a reason string."""
    ctx = _Ctx(tmp_path, {'Source/A.f90': st.STATE_F2C_FAIL})
    seen = {}

    def run(c):
        seen['fail_details'] = c.fail_details
    monkeypatch.setattr(edd_mods, '_run_fix', run)
    assert edd_mods.edd_fix_f2c_failures(ctx) == NEXT
    assert seen['fail_details'] == ''


def test_a_stem_that_already_has_a_cpp_is_skipped(tmp_path, monkeypatch):
    """The loop's population is 'no .cpp', not 'the table says F2C_FAIL'.

    ``parse_pipeline_failures`` reads two marker families: a generator
    ``[FAIL] x.cpp`` (nothing was emitted) and step3_parse's ``[FAIL]
    <source>`` for a file that failed to PARSE but was still emitted.  Only
    the first is an entry in the state table — measured on 016-json-fortran,
    56 markers and 54 F2C_FAIL stems, the difference being two large modules
    that were flagged while their ``.cpp`` exists.  Also what keeps a
    ``resume`` run from burning a fix flow on a file that is already
    converted.
    """
    cpp = tmp_path / 'cpp_candidates' / 'src'
    cpp.mkdir(parents=True)
    (cpp / 'kept.cpp').write_text('// emitted despite the parse marker\n')
    ctx = _Ctx(tmp_path, {'src/kept.F90': st.STATE_F2C_FAIL,
                          'src/broken.F90': st.STATE_F2C_FAIL})
    converted = []

    def run(c):
        converted.append(c.key)
        _convert(c, 'src/broken.F90')
        c.stem_status[c.key] = st.STATE_F2C_FAIL
        c.save()
    monkeypatch.setattr(edd_mods, '_run_fix', run)

    assert edd_mods.edd_fix_f2c_failures(ctx) == NEXT
    # The stem with a .cpp is settled already; only the one with none is sent
    # to the fix flow.  (populating the table is f2c.run's job — this asserts
    # the loop honours the artifact, which is the part that would otherwise
    # re-fix a file that is already converted.)
    assert converted == ['src/broken.F90']


def test_stems_converted_by_earlier_fix_in_same_round_are_skipped(
        tmp_path, monkeypatch):
    """When fixing one F2C_FAIL stem triggers reconversion that translates
    other stems in the same round, the remaining stems must be skipped."""
    ctx = _Ctx(tmp_path, {
        'src/a.F90': st.STATE_F2C_FAIL,
        'src/b.F90': st.STATE_F2C_FAIL,
        'src/c.F90': st.STATE_F2C_FAIL,
    })
    called = []

    def run(c):
        called.append(c.key)
        for k in ('src/a.F90', 'src/b.F90', 'src/c.F90'):
            _convert(c, k)
    monkeypatch.setattr(edd_mods, '_run_fix', run)

    assert edd_mods.edd_fix_f2c_failures(ctx) == NEXT
    assert called == ['src/a.F90']


def test_conversion_failed_matches_absolute_log_paths_and_rejects_fallback_stubs(tmp_path):
    """conversion_failed() must match [FAIL] /abs/path/nf_test/util.F against
    relative key 'nf_test/util.F', and translated() must reject '// Fallback stub' files."""
    cand = tmp_path / 'cpp_candidates'
    (cand / 'nf_test').mkdir(parents=True)
    (cand / 'other_dir').mkdir(parents=True)
    (cand / 'nf_test' / 'util.cpp').write_text(
        '// Fallback stub for unconverted Fortran file: util.F\n',
        encoding='utf-8',
    )
    (cand / 'nf_test' / 'ok.cpp').write_text(
        '#include "runtime/common.h"\nvoid ok() {}\n',
        encoding='utf-8',
    )
    (cand / 'other_dir' / 'util.cpp').write_text(
        '#include "runtime/common.h"\nvoid util() {}\n',
        encoding='utf-8',
    )
    (tmp_path / 'pipeline.log').write_text(
        '  [FAIL] /abs/corpus/nf_test/util.F\n',
        encoding='utf-8',
    )

    assert f2c_mod.conversion_failed(cand, 'nf_test/util.F') is True
    assert f2c_mod.conversion_failed(cand, 'other_dir/util.F') is False
    assert f2c_mod.conversion_failed(cand, 'nf_test/ok.F') is False

    assert f2c_mod.translated(cand, 'nf_test/util.F') is False
    assert f2c_mod.translated(cand, 'nf_test/ok.F') is True
    assert f2c_mod.translated(cand, 'other_dir/util.F') is True

    assert f2c_mod.converted(cand, 'nf_test/util.F') is False
    assert f2c_mod.converted(cand, 'nf_test/ok.F') is True
    assert f2c_mod.converted(cand, 'other_dir/util.F') is True


def test_triage_f2c_failures_three_tiers_and_scan_priority(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from edd import config, store
    from orch import edd_activities
    from orch.edd_types import F2cScanPendingInput

    # ── Tier 1: parse.json failures prioritized without invoking bisect ──
    cand1 = tmp_path / 't1' / 'cpp_candidates'
    work1 = cand1 / '.f2c_work'
    work1.mkdir(parents=True)
    (work1 / 'parse.json').write_text(json.dumps({
        'step': 'parse',
        'files': [
            {'source_path': '/repo/examples/pres.F', 'status': 'ok', 'errors': []},
            {'source_path': '/repo/nf_test/bad_parse.F', 'status': 'error', 'errors': ['bad token-DAG arm']},
        ],
    }))
    (work1 / 'generate.json').write_text(json.dumps({
        'files': [],
        'diagnostics': [{'severity': 'error', 'code': 'E_UNBOUND', 'message': 'unbound x', 'file': ''}],
    }))
    bisect_calls = []
    keys1 = ['examples/pres.F', 'nf_test/bad_parse.F']
    ord1, det1 = f2c_mod.triage_f2c_failures(
        cand1, keys1, bisect_fn=lambda *a, **kw: bisect_calls.append(1) or ([], {}),
    )
    assert ord1[0] == 'nf_test/bad_parse.F'
    assert ord1 == ['nf_test/bad_parse.F', 'examples/pres.F']
    assert '[parse] bad token-DAG arm' in det1['nf_test/bad_parse.F']
    assert bisect_calls == []

    # ── Tier 2: generate.json attributed error diagnostics prioritized ──
    cand2 = tmp_path / 't2' / 'cpp_candidates'
    work2 = cand2 / '.f2c_work'
    work2.mkdir(parents=True)
    (work2 / 'parse.json').write_text(json.dumps({
        'step': 'parse',
        'files': [
            {'source_path': '/repo/examples/pres.F', 'status': 'ok'},
            {'source_path': '/repo/nf_test/poison.F', 'status': 'ok'},
        ],
    }))
    (work2 / 'generate.json').write_text(json.dumps({
        'files': [],
        'diagnostics': [
            {'severity': 'error', 'code': 'E_UNBOUND', 'message': 'unbound y', 'file': '/repo/nf_test/poison.F'},
        ],
    }))
    ord2, det2 = f2c_mod.triage_f2c_failures(
        cand2, ['examples/pres.F', 'nf_test/poison.F'],
        bisect_fn=lambda *a, **kw: bisect_calls.append(2) or ([], {}),
    )
    assert ord2 == ['nf_test/poison.F', 'examples/pres.F']
    assert '[transpile] error[E_UNBOUND]: unbound y' in det2['nf_test/poison.F']
    assert bisect_calls == []

    # ── Tier 3: batch poisoning with file='' invokes bounded bisect and isolates culprit ──
    cand3 = tmp_path / 't3' / 'cpp_candidates'
    work3 = cand3 / '.f2c_work'
    work3.mkdir(parents=True)
    (work3 / 'parse.json').write_text(json.dumps({
        'step': 'parse',
        'files': [
            {'source_path': '/repo/examples/a.F', 'status': 'ok'},
            {'source_path': '/repo/examples/b.F', 'status': 'ok'},
            {'source_path': '/repo/nf_test/test_read.F', 'status': 'ok'},
            {'source_path': '/repo/nf_test/test_write.F', 'status': 'ok'},
        ],
    }))
    (work3 / 'generate.json').write_text(json.dumps({
        'files': [],
        'diagnostics': [
            {'severity': 'error', 'code': 'E_UNBOUND', 'message': "unbound reference 'ndims'", 'file': ''},
        ],
    }))
    log3 = tmp_path / 't3' / 'pipeline.log'
    log3.write_text(
        '# alforce pipeline log\n'
        '# command: python3 scripts_v2/run_pipeline.py --to-step transpile --fc gfortran '
        '--output-dir /old/out --force /repo/examples/a.F /repo/examples/b.F\n'
        '  [WARN] /repo/examples/a.F: no output from pipeline\n'
        '  [FAIL] examples/a.cpp — generator error, no .cpp produced\n'
    )
    monkeypatch.setattr(
        f2c_mod,
        '_probe_transpile_subset',
        lambda _cmd, srcs, **kw: (
            ('/repo/nf_test/test_read.F' in srcs, "error[E_UNBOUND]: unbound reference 'ndims'")
            if '/repo/nf_test/test_read.F' in srcs
            else (False, '')
        ),
    )
    db3 = tmp_path / 't3' / 'state.db'
    keys3 = ['examples/a.F', 'examples/b.F', 'nf_test/test_read.F', 'nf_test/test_write.F']
    with store.Store(db3) as s:
        for k in keys3:
            s.stems.set_status('demo', k, 'F2C_FAIL')
        # Give innocent file more attempts? Wait: verify max_fix_attempts filtering keeps only eligible.
        s.stems.set_fix_attempt('demo', 'examples/b.F', 5)
    ctx3 = SimpleNamespace(
        cpp_candidates=cand3,
        tuning=config.Tuning(max_fix_attempts=3),
    )
    monkeypatch.setattr(edd_activities, '_build_ctx', lambda **kw: (ctx3, tmp_path / 't3', db3, 'demo'))
    scan = edd_activities.u_f2c_scan_pending(F2cScanPendingInput())
    assert [p.key for p in scan.pending] == [
        'nf_test/test_read.F',
        'examples/a.F',
        'nf_test/test_write.F',
    ]
    assert "[transpile-bisect] error[E_UNBOUND]: unbound reference 'ndims'" in scan.pending[0].fail_details


def test_run_pipeline_exit_on_error_handling(tmp_path, monkeypatch):
    """run_pipeline(..., exit_on_error=False) returns log_path on in-pipeline crashes."""
    import importlib.util
    import pytest

    cp_path = Path(__file__).resolve().parents[2] / '.github/skills/convert/scripts/convert_project.py'
    spec = importlib.util.spec_from_file_location('convert_project_under_test', cp_path)
    assert spec and spec.loader
    cp_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cp_mod)

    src = tmp_path / 'a.f90'
    src.write_text('end program\n')
    out_dir = tmp_path / 'cpp_candidates'
    cfg = {'fc': 'gfortran', 'include_dirs': []}

    # 1) rc=1 with Traceback / [F2C_ERROR] + exit_on_error=False -> returns log_path
    def _crash_stream(_cmd, logf, _timeout):
        logf.write(
            'Traceback (most recent call last):\n'
            '  File "src/alforce/lowering/bound_expr.py", line 593, in lower_bound_expr\n'
            '    assert isinstance(lc, SourceChild) and isinstance(rc, SourceChild)\n'
            'AssertionError\n'
            '  [F2C_ERROR] Pipeline crashed:\n'
        )
        return 1

    monkeypatch.setattr(cp_mod, '_stream_subprocess', _crash_stream)
    res = cp_mod.run_pipeline([src], out_dir, cfg, exit_on_error=False)
    assert res == out_dir.parent / 'pipeline.log'
    assert res.exists()

    # 2) Same failure with default exit_on_error=True raises SystemExit(1)
    with pytest.raises(SystemExit) as sysexc:
        cp_mod.run_pipeline([src], out_dir, cfg)
    assert sysexc.value.code == 1

    # 3) Timeout (rc=-1) raises RuntimeError even with exit_on_error=False
    monkeypatch.setattr(cp_mod, '_stream_subprocess', lambda *_a, **_kw: -1)
    with pytest.raises(RuntimeError, match='killed/timed out'):
        cp_mod.run_pipeline([src], out_dir, cfg, exit_on_error=False)

    # 4) Pre-discover CLI error (rc=2 with no Traceback/[F2C_ERROR]/.f2c_work) raises RuntimeError
    monkeypatch.setattr(cp_mod, '_stream_subprocess', lambda _cmd, logf, _t: logf.write('usage error\n') or 2)
    with pytest.raises(RuntimeError, match='failed before transpilation'):
        cp_mod.run_pipeline([src], out_dir, cfg, exit_on_error=False)


def test_parse_pipeline_crash_and_triage_interleaved(tmp_path):
    """_parse_pipeline_crash ignores post-traceback stdout noise and feeds Tier-3 triage."""
    log_path = tmp_path / 'pipeline.log'
    log_path.write_text(
        '# command: python3 scripts_v2/run_pipeline.py --to-step transpile --fc gfortran '
        '--output-dir /old/out --force /repo/a.F /repo/b.F\n'
        'Traceback (most recent call last):\n'
        '  File "/repo/src/alforce/lowering/bound_expr.py", line 593, in lower_bound_expr\n'
        '    assert isinstance(lc, SourceChild) and isinstance(rc, SourceChild)\n'
        '           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n'
        'AssertionError\n'
        '  [F2C_ERROR] Pipeline crashed: \n'
        '[DONE] parse\n'
        '[RUN ] fallback (in-process)\n'
        '# return code: 1\n'
    )
    summary = f2c_mod._parse_pipeline_crash(log_path)
    assert 'bound_expr.py' in summary
    assert 'line 593' in summary
    assert 'AssertionError' in summary
    assert 'assert isinstance(lc, SourceChild)' in summary

    # Empty generate.json / no generate.json + crash log -> Tier-3 bisect fires when t1 is empty
    cand = tmp_path / 'cpp_candidates'
    work = cand / '.f2c_work'
    work.mkdir(parents=True)
    (work / 'parse.json').write_text('{"step":"parse","files":[{"source_path":"/repo/a.F","status":"ok"},{"source_path":"/repo/b.F","status":"ok"}]}')
    seen_bisect = []
    ordered, details = f2c_mod.triage_f2c_failures(
        cand, ['a.F', 'b.F'], log_path=log_path,
        bisect_fn=lambda lp, ok_map, keys: (seen_bisect.append((lp, keys)) or ['b.F'], {'b.F': '[transpile-bisect] AssertionError'}),
    )
    assert seen_bisect == [(log_path, ['a.F', 'b.F'])]
    assert ordered == ['b.F', 'a.F']
    assert 'AssertionError' in details['b.F']
    assert 'AssertionError' in details['a.F']

    # When Tier-1 parse failure exists in eligible_keys, Tier-1 still takes precedence over crash bisect
    (work / 'parse.json').write_text('{"step":"parse","files":[{"source_path":"/repo/a.F","status":"error","errors":[{"code":"E_PARSE","message":"bad"}]}]}')
    seen_bisect2 = []
    ord_t1, det_t1 = f2c_mod.triage_f2c_failures(
        cand, ['a.F', 'b.F'], log_path=log_path,
        bisect_fn=lambda *a, **kw: seen_bisect2.append(1) or ([], {}),
    )
    assert seen_bisect2 == []
    assert ord_t1 == ['a.F', 'b.F']
    assert '[parse]' in det_t1['a.F']


def test_u_f2c_scan_pending_skips_settled_fix_rounds(tmp_path, monkeypatch):
    """u_f2c_scan_pending sets next_fix_round past already-finalized rounds."""
    from types import SimpleNamespace

    from edd import config, store
    from orch import edd_activities
    from orch.edd_types import F2cScanPendingInput

    db_path = tmp_path / 'state.db'
    cand = tmp_path / 'cpp_candidates'
    cand.mkdir()
    key = 'app/argument.f90'
    with store.Store(db_path) as s:
        s.stems.set_status('tblite', key, 'F2C_FAIL')
        for r in (1, 2):
            uk = f'fix:finalize:tblite:{key}:{r}'
            ex = s.units.start(uk, corpus='tblite', stage='convert', kind='fix_finalize')
            s.units.finish(uk, exec_id=ex, status='completed', outcome='ok', result={})

    ctx = SimpleNamespace(
        cpp_candidates=cand,
        tuning=config.Tuning(max_fix_attempts=3),
    )
    monkeypatch.setattr(edd_activities, '_build_ctx', lambda **kw: (ctx, tmp_path, db_path, 'tblite'))
    monkeypatch.setattr(f2c_mod, 'converted', lambda *a, **kw: False)
    monkeypatch.setattr(f2c_mod, 'parse_pipeline_errors', lambda _p: {})
    monkeypatch.setattr(
        f2c_mod,
        'triage_f2c_failures',
        lambda _c, eligible, log_path=None: (list(eligible), {k: 'err' for k in eligible}),
    )

    scan = edd_activities.u_f2c_scan_pending(F2cScanPendingInput())
    assert len(scan.pending) == 1
    assert scan.pending[0].key == key
    assert scan.pending[0].next_fix_round == 3

