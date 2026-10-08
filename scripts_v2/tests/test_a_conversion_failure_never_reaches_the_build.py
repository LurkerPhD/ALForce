"""A stem the conversion could not translate must not reach the BUILD.

``edd_ensure_candidates`` (``f2c.run``) marks every source that produced no
``.cpp`` as ``F2C_FAIL`` and then writes ``F2C COMPLETE`` with an OK colour.
Nothing downstream consumed that mark: ``edd_fix_f2c_failures`` only acts
under ``--fix``, and ``edd_load_state`` in ``allcpp`` mode rewrites EVERY
stem to PASS ("assume every stem is already converted"), so the flow walked
straight into the whole-tree build and died there —

    Converted: 41 / 59 files have .cpp
      (excluded 18 pipeline [FAIL] files)
    F2C COMPLETE
    mode=allcpp: all 59 stems → PASS (full-C++ baseline)
    ... baseline StemState.BUILD — aborting
    ninja: error: '.../curr/cpp_candidates/src/json_kinds.cpp' missing

— reporting the failure as a BUILD_FAIL in a file the conversion never
produced.  Measured on 016-json-fortran (2026-10-08): the author read 18
``F2C_FAIL`` on disk while the run printed ``F2C COMPLETE`` (OK) and "all 59
stems → PASS", and the only visible symptom was a missing-file ninja error.

A conversion failure is a fact about the run, not a warnable detail, so the
flow must STOP at it: the gate below runs after the fix flow has had its
chance and before anything reaches the build, and it aborts in every mode
(``allcpp`` and the stem loop alike) while naming the stems and why they
failed.  The F2C marks also survive to the table so the next run sees them.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import state as st  # noqa: E402
from edd import modules as _modules  # noqa: E402,F401  (registers the flows)
from edd.mod import NEXT, ABORT, MODULES  # noqa: E402
from edd.modules import edd_mods  # noqa: E402

# The generator's own marker pair, the shape f2c.parse_pipeline_errors reads.
_PIPELINE_LOG = (
    "  [WARN] /p/src/json_kinds.F90: HIR gate: unit 'json_kinds' references "
    "variable 'logical_kinds' which resolves to no symbol in the scoped "
    "symbol table\n"
    "  [FAIL] src/json_kinds.cpp — generator error, no .cpp produced\n"
)


class _Args:
    def __init__(self, all_cpp=False, fix=False):
        self.all_cpp = all_cpp
        self.fix = fix
        self.target = None
        self.resume = False
        self.batches = 3


class _Ctx:
    """The slice of EddContext the gate touches."""

    def __init__(self, tmp_path, states, args):
        self.target_dir = tmp_path
        self.state_path = tmp_path / 'f2c_state.json'
        self.cpp_candidates = tmp_path / 'cpp_candidates'
        self.args = args
        self.fix = args.fix
        self.stem_status = {}
        self.cpp_candidates.mkdir(exist_ok=True)
        st.save_state(self.state_path,
                      {k: st._coerce(v) for k, v in states.items()})

    def save(self):
        st.save_state(self.state_path, self.stem_status)


def _gate(ctx):
    """The module under test, by name — the flow registers it; a rename here
    must fail this test rather than silently dropping the guard."""
    return MODULES['edd_f2c_failures_are_fatal'].run(ctx)


def test_the_flow_gates_on_conversion_failure_before_the_build():
    """A guard that is not IN the flow is not a guard.

    The gate must sit after the fix flow (so ``--fix`` still gets its
    chance) and before both the build-failure sweep and the state load —
    the load is what rewrites every stem to PASS in allcpp mode.
    """
    flow = edd_mods.edd_flow(None)
    order = [i for i, item in enumerate(flow) if isinstance(item, str)]
    names = [flow[i] for i in order]
    assert 'edd_f2c_failures_are_fatal' in names, names
    gate = names.index('edd_f2c_failures_are_fatal')
    assert names.index('edd_fix_f2c_failures') < gate, names
    assert gate < names.index('edd_fix_build_failures'), names
    assert gate < names.index('edd_load_state'), names


def test_a_stem_with_no_cpp_aborts_the_run(tmp_path):
    """The measured case: F2C_FAIL on disk, build otherwise reachable."""
    ctx = _Ctx(tmp_path, {'src/json_kinds.F90': st.STATE_F2C_FAIL,
                          'src/ok.F90': st.STATE_TODO},
               _Args(all_cpp=True))
    (tmp_path / 'pipeline.log').write_text(_PIPELINE_LOG)
    assert _gate(ctx) == ABORT


def test_the_abort_names_the_stems_and_their_errors(tmp_path, capsys):
    """The author must not have to read a ninja error to learn why."""
    ctx = _Ctx(tmp_path, {'src/json_kinds.F90': st.STATE_F2C_FAIL},
               _Args(all_cpp=True))
    (tmp_path / 'pipeline.log').write_text(_PIPELINE_LOG)
    _gate(ctx)
    out = capsys.readouterr().out + capsys.readouterr().err
    assert 'src/json_kinds.F90' in out, out
    assert 'logical_kinds' in out, out


def test_the_marks_survive_the_abort(tmp_path):
    """The next run must still see them — an abort that erases the reason
    would make the failure invisible one run later."""
    ctx = _Ctx(tmp_path, {'src/json_kinds.F90': st.STATE_F2C_FAIL},
               _Args(all_cpp=True))
    (tmp_path / 'pipeline.log').write_text(_PIPELINE_LOG)
    _gate(ctx)
    assert (st.load_state(ctx.state_path)['src/json_kinds.F90']
            == st.STATE_F2C_FAIL)


def test_a_clean_conversion_is_not_blocked(tmp_path):
    """The guard must be a no-op on a corpus that converted."""
    ctx = _Ctx(tmp_path, {'src/a.F90': st.STATE_PASS,
                          'src/b.F90': st.STATE_TODO},
               _Args(all_cpp=True))
    assert _gate(ctx) == NEXT
