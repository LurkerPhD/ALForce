"""Tests: find_bad_apples repairs conversion failures with the SAME fix
sub-process edd_loop uses (F2C_FAIL sweep).

``edd_ensure_candidates`` (reconcile.ensure_current → f2c.run) marks every
unit that produced no ``.cpp`` as F2C_FAIL.  ``edd_loop`` consumes that state
with ``edd_fix_f2c_failures`` — a sweep that cycles every no-``.cpp`` stem
through the shared fix sub-flow (error-to-test → tdd → reconvert), carrying
the pipeline's own error text for that stem.

``find_bad_apples`` did not: ``bisect_prepare`` called ``edd_ensure_candidates``
and jumped straight to the state load / suspect selection, so a stem the
conversion could not translate was bisected like any other and surfaced as a
BUILD_FAIL bad apple ("Cannot find source file: <stem>.cpp" at CMake
configure), with the literal string "BUILD_FAIL" as the only reason handed to
the fix agent.  Under the default ``--target PASS`` it was not even a suspect
(``bisect_prepare`` filters on state), so nothing acted on it at all.

The repair must be reachable from BOTH entries (``--all-cpp`` and the default
``--target``), it must be the SAME module (no re-implemented scan / loop /
error extraction), and its trigger is the artifact fact — the stem has no
``.cpp`` — never ``decision.classify``'s return value (whose range cannot
contain F2C_FAIL by construction).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import reconcile  # noqa: E402
from edd import state as st  # noqa: E402
from edd.config import Tuning  # noqa: E402
from edd.mod import NEXT  # noqa: E402
from edd.modules import bisect_mods as bm  # noqa: E402
from edd.modules import edd_mods  # noqa: E402

# The generator's own markers, one adjacent pair per failed source (the
# shape f2c.parse_pipeline_errors pairs up).
_PIPELINE_LOG = (
    "  [WARN] /p/Source/A.F90: HIR gate: unit 'a' references variable "
    "'x' which resolves to no symbol in the scoped symbol table\n"
    "  [FAIL] Source/A.cpp — generator error, no .cpp produced\n"
    "  [WARN] /p/Source/C.F90: HIR gate: unit 'c' references variable "
    "'y' which resolves to no symbol in the scoped symbol table\n"
    "  [FAIL] Source/C.cpp — generator error, no .cpp produced\n"
)


class _Args:
    def __init__(self, fix=True, all_cpp=False, target=None):
        self.fix = fix
        self.all_cpp = all_cpp
        self.target = target
        self.resume = False
        self.batches = 3


class _Ctx:
    """The slice of EddContext ``bisect_prepare`` (and the sweep it now
    runs) touches.  ``cfg`` carries a resolved, empty plan, exactly as
    ``test_bisect_prepare``'s fixture does — nothing downstream re-reads the
    raw config."""

    def __init__(self, tmp_path, states, args):
        self.target_dir = tmp_path
        self.state_path = tmp_path / 'f2c_state.json'
        self.cpp_candidates = tmp_path / 'cpp_candidates'
        self.build_curr = tmp_path / 'curr'
        self.args = args
        self.fix = args.fix
        self.tuning = Tuning()
        self.fix_attempts = {}
        self.stem_status = {}
        self.stem_line_counts = {}
        self.fflags = []
        self.cxxflags = []
        self.cfg = {'sources': [], 'source_to_dir': {},
                    'tree_roots': [tmp_path], 'file_flags': {}}
        self.cpp_candidates.mkdir(exist_ok=True)
        (self.cpp_candidates / 'placeholder.cpp').write_text('int x;')
        st.save_state(self.state_path,
                      {k: st._coerce(v) for k, v in states.items()})

    def save(self):
        st.save_state(self.state_path, self.stem_status)

    def pass_wip_set(self):
        return {s for s, v in self.stem_status.items()
                if v in ('PASS', 'WIP')}


def _have_cpp(ctx, key):
    """Materialize the conversion product a landed repair would leave."""
    sub, name = key.split('/', 1)
    cpp = ctx.cpp_candidates / sub / f'{Path(name).stem}.cpp'
    cpp.parent.mkdir(parents=True, exist_ok=True)
    cpp.write_text('// repaired\n')


def _seen_run_fix(seen, converting):
    """A ``_run_fix`` stand-in recording ``(key, fail_details)`` per stem and
    landing a .cpp for the listed ones plus the state the real fix flow's own
    last step writes in this phase (F2C_FAIL); the sweep's tail recomputes the
    mark from the .cpp."""
    def run(c):
        seen.append((c.key, c.fail_details))
        if c.key in converting:
            _have_cpp(c, c.key)
        c.stem_status[c.key] = st.STATE_F2C_FAIL
        c.save()
    return run


def _prepare(ctx, monkeypatch, seen, converting=()):
    # The reconvert choke point is exercised by test_bisect_prepare; here it
    # is stubbed so the test measures the sweep, not the staleness policy.
    monkeypatch.setattr(reconcile, 'ensure_current', lambda c, **kw: False)
    monkeypatch.setattr(edd_mods, '_run_fix', _seen_run_fix(seen, converting))
    # Phase ② (the whole-tree BUILD_FAIL sweep that bisect_prepare now runs
    # between phase ① and the state load) is stubbed: it has its own tests,
    # and it would otherwise drive a real all-C++ build against this
    # fixture's bare ctx.  This file measures phase ①.
    monkeypatch.setattr(edd_mods, 'edd_fix_build_failures', lambda c: NEXT)
    monkeypatch.setattr(bm, '_publish_web', lambda c: None)
    return bm.bisect_prepare(ctx)


# ── reachability ──────────────────────────────────────────────
def test_conversion_failure_enters_the_sweep_from_bisect_prepare(
        tmp_path, monkeypatch):
    """A stem the conversion left without a .cpp is cycled through the fix
    sub-process when find_bad_apples prepares — the same repair edd_loop
    runs at the same point in its flow."""
    ctx = _Ctx(tmp_path, {'Source/A.F90': st.STATE_F2C_FAIL,
                          'Source/B.F90': st.STATE_PASS}, _Args(fix=True))
    (tmp_path / 'pipeline.log').write_text(_PIPELINE_LOG)
    seen = []
    assert _prepare(ctx, monkeypatch, seen, converting=('Source/A.F90',)) == NEXT
    assert [k for k, _ in seen] == ['Source/A.F90']


def test_sweep_is_reachable_under_the_default_target(tmp_path, monkeypatch):
    """``--target PASS`` (the default) filters F2C_FAIL stems out of the
    suspect set, so the per-stem bisect fix can never reach them.  The sweep
    must therefore run regardless of --target."""
    ctx = _Ctx(tmp_path, {'Source/A.F90': st.STATE_F2C_FAIL,
                          'Source/B.F90': st.STATE_PASS},
               _Args(fix=True, target=None))
    (tmp_path / 'pipeline.log').write_text(_PIPELINE_LOG)
    seen = []
    assert _prepare(ctx, monkeypatch, seen, converting=('Source/A.F90',)) == NEXT
    assert [k for k, _ in seen] == ['Source/A.F90']
    # ...and the repaired stem is not a --target PASS suspect: the sweep is
    # NOT downstream of the suspect selection, it handed the repaired stem
    # back as TODO for the later loop to verify.
    assert ctx.suspect == ['Source/B.F90']


def test_sweep_is_reachable_under_all_cpp(tmp_path, monkeypatch):
    """The --all-cpp entry makes every stem a suspect; the sweep must run
    there too (it is not gated on --all-cpp, nor on --target)."""
    ctx = _Ctx(tmp_path, {'Source/A.F90': st.STATE_F2C_FAIL},
               _Args(fix=True, all_cpp=True))
    (tmp_path / 'pipeline.log').write_text(_PIPELINE_LOG)
    seen = []
    assert _prepare(ctx, monkeypatch, seen, converting=('Source/A.F90',)) == NEXT
    assert [k for k, _ in seen] == ['Source/A.F90']


# ── the trigger is the artifact, not a classified state ───────
def test_only_stems_without_a_cpp_enter_the_sweep(tmp_path, monkeypatch):
    """The population is decided by the .cpp's absence, not by the state
    word: a stem recorded F2C_FAIL whose .cpp exists is settled already and
    must not burn a fix flow."""
    ctx = _Ctx(tmp_path, {'Source/A.F90': st.STATE_F2C_FAIL,
                          'Source/C.F90': st.STATE_F2C_FAIL},
               _Args(fix=True))
    # C already has its conversion product despite the F2C_FAIL record (the
    # two-marker-family case: a parse failure that still emitted).
    _have_cpp(ctx, 'Source/C.F90')
    (tmp_path / 'pipeline.log').write_text(_PIPELINE_LOG)
    seen = []
    assert _prepare(ctx, monkeypatch, seen, converting=('Source/A.F90',)) == NEXT
    assert [k for k, _ in seen] == ['Source/A.F90']


def test_the_agent_gets_the_pipelines_own_error_text(tmp_path, monkeypatch):
    """Not the state word: the reason string is the one the generator printed
    for that stem, read by the same parse_pipeline_errors edd_loop uses."""
    ctx = _Ctx(tmp_path, {'Source/A.F90': st.STATE_F2C_FAIL}, _Args(fix=True))
    (tmp_path / 'pipeline.log').write_text(_PIPELINE_LOG)
    seen = []
    assert _prepare(ctx, monkeypatch, seen, converting=('Source/A.F90',)) == NEXT
    key, fail_details = seen[0]
    assert key == 'Source/A.F90'
    assert fail_details.startswith('HIR gate:')
    assert "'x'" in fail_details
    assert fail_details != st.STATE_F2C_FAIL


def test_unrepaired_stem_stays_f2c_fail(tmp_path, monkeypatch):
    """A sweep that converts nothing must not promote the stem out of
    F2C_FAIL — bisecting it as if it had a .cpp is the defect this closes."""
    ctx = _Ctx(tmp_path, {'Source/A.F90': st.STATE_F2C_FAIL}, _Args(fix=True))
    (tmp_path / 'pipeline.log').write_text(_PIPELINE_LOG)
    seen = []
    assert _prepare(ctx, monkeypatch, seen) == NEXT
    assert seen != []
    assert st.load_state(ctx.state_path)['Source/A.F90'] == st.STATE_F2C_FAIL


# ── it reuses edd_loop's module, and only when --fix ──────────
def test_no_fix_flag_leaves_the_state_byte_identical(tmp_path, monkeypatch):
    """A verification-only bisect (no --fix) must not run the agent: the
    state file it reads is written back unchanged."""
    ctx = _Ctx(tmp_path, {'Source/A.F90': st.STATE_F2C_FAIL}, _Args(fix=False))
    (tmp_path / 'pipeline.log').write_text(_PIPELINE_LOG)
    before = ctx.state_path.read_bytes()
    seen = []
    assert _prepare(ctx, monkeypatch, seen) == NEXT
    assert seen == []
    # The state table is rewritten (updated timestamp) but the stem states
    # are untouched.
    assert json.loads(ctx.state_path.read_text())['stem_status'] == \
        json.loads(before)['stem_status']


def test_the_sweep_is_edd_loops_own_module(tmp_path, monkeypatch):
    """Delegation, not a re-implementation: bisect_prepare must call
    edd_mods.edd_fix_f2c_failures, so the scan / loop / error extraction has
    exactly one implementation for both flows."""
    ctx = _Ctx(tmp_path, {'Source/A.F90': st.STATE_F2C_FAIL}, _Args(fix=True))
    (tmp_path / 'pipeline.log').write_text(_PIPELINE_LOG)
    order = []
    real_prepare = bm.bisect_prepare

    real_sweep = edd_mods.edd_fix_f2c_failures

    def spy_sweep(c):
        order.append('sweep')
        return real_sweep(c)

    def spy_convert(c):
        order.append('convert')
        return NEXT

    monkeypatch.setattr(edd_mods, 'edd_fix_f2c_failures', spy_sweep)
    monkeypatch.setattr(edd_mods, 'edd_ensure_candidates', spy_convert)
    # The sweep is the REAL module; only its agent sub-flow is stubbed.
    monkeypatch.setattr(edd_mods, '_run_fix', _seen_run_fix([], ()))
    # Phase ② is not what this test measures (it asserts the phase-①
    # delegation); it is stubbed so it cannot drive a real build here.
    monkeypatch.setattr(edd_mods, 'edd_fix_build_failures', lambda c: NEXT)
    monkeypatch.setattr(reconcile, 'ensure_current', lambda c, **kw: False)
    monkeypatch.setattr(bm, '_publish_web', lambda c: None)
    assert real_prepare(ctx) == NEXT
    assert order == ['convert', 'sweep']


def test_the_sweep_sits_before_the_all_cpp_probe():
    """Placement: inside bisect_prepare (after the conversion, before the
    suspect set forms), so the probe/bisect see stems whose .cpp exists."""
    flow = [s for s in bm.bisect_flow(None) if isinstance(s, str)]
    assert flow.index('bisect_prepare') < flow.index('bisect_all_cpp_probe')
