"""The F2C conversion repair records only F2C_FAIL — never a runtime state.

``edd_mods.edd_fix_f2c_failures`` cycles every stem without a ``.cpp``
through the SAME fix sub-flow the per-stem runtime path uses.  The two
phases, however, have different state vocabularies:

* the F2C phase's ONLY state is ``F2C_FAIL`` — the stem produced no
  ``.cpp`` — and the artifact (does ``<cpp_candidates>/<sub>/<stem>.cpp``
  exist) decides it, recomputed for every stem the loop touched once the
  loop is over.  A stem that converted is handed back as ``TODO`` (pending
  the next stage), never with a runtime state;
* the runtime phase's ``WIP`` means "unverified work — re-verify next
  cycle", and it belongs to the runtime path, whose stems all have a
  conversion product by then.

The shared flow's last step landed ``WIP`` unconditionally, so a stem whose
fix did NOT convert it was promoted out of F2C_FAIL — measured on
016-json-fortran: ``Marked 4 pipeline-failed files as F2C_FAIL`` beside
``Stem src/json_file_module.F90 kept as WIP for re-verification`` (that
file still had no ``.cpp``), leaving the table with F2C_FAIL 0 while only
55/59 files were converted.  A table that reads "converted" for a stem
with no translation unit is what makes the build fail on a missing file.

The runtime path (``ctx.fail_status`` != F2C_FAIL) must keep landing WIP:
that landing is its contract, not the defect.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import state as st  # noqa: E402
from edd.config import Tuning  # noqa: E402
from edd.mod import NEXT, RETRY  # noqa: E402
from edd.modules import edd_mods  # noqa: E402
from edd.modules import error_to_test_mods as et  # noqa: E402

TRIGGER = ('BUILD_FAIL', 'CRASHED', 'DIFF', 'SLOW', 'TIMEOUT', 'F2C_FAIL')
RUNTIME_STATES = (st.STATE_WIP, st.STATE_BUILD, st.STATE_DIFF,
                  st.STATE_TIMEOUT, st.STATE_SLOW, st.STATE_CRASHED)
F2C_FAIL = st.STATE_F2C_FAIL


class _Args:
    def __init__(self, fix=True):
        self.fix = fix
        self.agent = 'dummy'


class _Ctx:
    """Minimal ctx: the fields the conversion repair and the shared flow's
    landing step (``stem_keep_wip``) own."""

    def __init__(self, tmp_path, states, fix=True):
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.state_path = tmp_path / 'f2c_state.json'
        self.cpp_candidates = tmp_path / 'cpp_candidates'
        self.build_curr = tmp_path / 'curr'
        self.args = _Args(fix=fix)
        self.fix = fix
        self.tuning = Tuning(fix_trigger_states=TRIGGER)
        self.fix_attempts = {}
        self.stem_status = {}
        self.calls = []
        self.landed = {}
        st.save_state(self.state_path,
                      {k: st._coerce(v) for k, v in states.items()})

    def save(self):
        st.save_state(self.state_path, self.stem_status)


def _convert(ctx, key):
    """Produce the conversion product a landed repair would leave."""
    sub, name = key.split('/', 1)
    cpp = ctx.cpp_candidates / sub / f'{Path(name).stem}.cpp'
    cpp.parent.mkdir(parents=True, exist_ok=True)
    cpp.write_text('// repaired\n')
    return cpp


def _has_cpp(ctx, key):
    sub, name = key.split('/', 1)
    return (ctx.cpp_candidates / sub / f'{Path(name).stem}.cpp').exists()


def _landing_run(ctx, converting=()):
    """A ``_run_fix`` stand-in that runs the REAL last step of the shared fix
    flow — ``stem_keep_wip``, one of the two sites that used to land WIP
    unconditionally.  The agent / verify / tdd modules have their own tests
    and would drive an external agent.  The state the flow WROTE is recorded
    verbatim, so the assertion is about the landing the phase performs, not
    about a mark some later module corrected.
    """
    def run(c):
        c.calls.append(c.key)
        if c.key in converting:
            _convert(c, c.key)
        et.stem_keep_wip(c)
        c.landed[c.key] = c.stem_status[c.key]
    return run


# ── invariant 1: the F2C phase never writes a runtime state ────
def test_an_unconverted_stem_is_never_promoted_out_of_f2c_fail(
        tmp_path, monkeypatch):
    """A stem the repair did not convert must stay F2C_FAIL — the flow must
    not hand it the runtime phase's WIP, which is what made F2C_FAIL read 0
    with .cpp still missing."""
    ctx = _Ctx(tmp_path, {'Source/A.F90': F2C_FAIL, 'Source/B.F90': F2C_FAIL})
    monkeypatch.setattr(edd_mods, '_run_fix',
                        _landing_run(ctx, converting=('Source/B.F90',)))
    assert edd_mods.edd_fix_f2c_failures(ctx) == NEXT
    assert ctx.landed['Source/A.F90'] == F2C_FAIL
    assert ctx.landed['Source/A.F90'] not in RUNTIME_STATES


def test_a_failed_extraction_in_the_f2c_phase_keeps_f2c_fail(
        tmp_path, monkeypatch):
    """The other WIP site: a stem whose gap test could not be extracted is
    re-tried by the flow, not promoted — the F2C phase has no runtime state
    to give it."""
    ctx = _Ctx(tmp_path, {'Source/A.F90': F2C_FAIL})
    ctx.key = 'Source/A.F90'
    ctx.fail_status = F2C_FAIL
    ctx.et_done = False
    monkeypatch.setattr(et, 'git_status_all', lambda *a, **k: {
        'by_type': {'untracked': {'tests': {'all': []}}}})
    monkeypatch.setattr(et.gap_mod, 'cleanup_invalid_tests', lambda files: None)
    assert et.et_check_extracted(ctx) == RETRY
    assert st.load_state(ctx.state_path)['Source/A.F90'] == F2C_FAIL


# ── invariant 2: the F2C repair writes no state at all ─────────
def test_the_f2c_repair_reconciles_nothing(tmp_path, monkeypatch):
    """The F2C phase keeps NO state while it runs: after the loop every stem
    is exactly as it was at entry.  In particular the loop does NOT reconcile
    the marks against the artifact — ``Source/C.F90`` has a ``.cpp`` yet still
    carries ``F2C_FAIL`` here, because that judgment belongs to ``f2c.run``
    (which would set a converted stem TODO), not to this loop."""
    ctx = _Ctx(tmp_path, {'Source/A.F90': F2C_FAIL, 'Source/B.F90': F2C_FAIL,
                          'Source/C.F90': F2C_FAIL})
    # C already has its conversion product (the two-marker-family case: the
    # parse failed, the emitter still wrote the file).
    _convert(ctx, 'Source/C.F90')
    monkeypatch.setattr(edd_mods, '_run_fix',
                        _landing_run(ctx, converting=('Source/B.F90',)))
    assert edd_mods.edd_fix_f2c_failures(ctx) == NEXT
    state = st.load_state(ctx.state_path)
    # every stem still carries its entry mark: the loop wrote nothing ...
    assert {k for k, v in state.items() if v == F2C_FAIL} == set(state)
    assert {k for k in state if not _has_cpp(ctx, k)} == {'Source/A.F90'}
    # ... and none was handed a runtime state.
    assert all(v not in RUNTIME_STATES for v in state.values())


# ── invariant 3: the runtime path is unchanged ─────────────────
def test_the_runtime_path_still_lands_wip(tmp_path, monkeypatch):
    """Outside the F2C phase the landing is ``WIP`` exactly as before — the
    gate must not disarm the runtime repair's own re-verification mark."""
    ctx = _Ctx(tmp_path / 'kept', {'Source/A.F90': st.STATE_DIFF})
    ctx.key = 'Source/A.F90'
    ctx.fail_status = st.STATE_DIFF
    assert et.stem_keep_wip(ctx) == NEXT
    assert st.load_state(ctx.state_path)['Source/A.F90'] == st.STATE_WIP

    ctx2 = _Ctx(tmp_path / 'extract', {'Source/A.F90': st.STATE_BUILD})
    ctx2.key = 'Source/A.F90'
    ctx2.fail_status = st.STATE_BUILD
    ctx2.et_done = False
    monkeypatch.setattr(et, 'git_status_all', lambda *a, **k: {
        'by_type': {'untracked': {'tests': {'all': []}}}})
    monkeypatch.setattr(et.gap_mod, 'cleanup_invalid_tests', lambda files: None)
    assert et.et_check_extracted(ctx2) == RETRY
    assert st.load_state(ctx2.state_path)['Source/A.F90'] == st.STATE_WIP
