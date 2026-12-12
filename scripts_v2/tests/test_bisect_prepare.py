"""Tests for bisect_prepare's cpp_candidates freshness handling.

The MODULE/USE dependency index is built from ``cpp_candidates/parse.json``.
``bisect_prepare`` must reconcile staleness BEFORE building that index: an
index built from a stale parse.json (predating a reconvert) misclassifies
module producers whose USE edges are missing as consumer-free, dropping them
into layer 0 next to their own consumers and bypassing ``producer_ready``
gating (the BD_PARAM_USE_IFs bug: producer and consumer in the same layer).
"""
import sys
import json
import os
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.modules import bisect_mods as bm  # noqa: E402
from edd.mod import NEXT  # noqa: E402
from edd import reconcile  # noqa: E402
from edd import state as st  # noqa: E402


def _ctx(tmp_path, monkeypatch):
    from edd.modules import edd_mods  # noqa: F401

    class Args:
        target = None
        batches = 4
        resume = False

    class Ctx:
        target_dir = tmp_path
        state_path = tmp_path / 'f2c_state.json'
        cpp_candidates = tmp_path / 'cpp_candidates'
        build_curr = tmp_path / 'curr'
        args = Args()
        # A resolved plan, as the front end produces (scripts_v2.build_plan): the
        # downstream reads the plan and never the raw config, so a fixture
        # that hands over only 'source_dirs' is not a config any code past
        # the front end accepts.  This one describes a corpus with no
        # sources, which is what these tests exercise.
        cfg = {'sources': [],
               'source_to_dir': {}, 'tree_roots': [tmp_path],
               'file_flags': {}}
        stem_status = {}
        fflags = []
        cxxflags = []

        def pass_wip_set(self):
            return {s for s, v in self.stem_status.items()
                    if v in ('PASS', 'WIP')}

    # No scan stub: scanning is the front end's job, and the fixture's cfg
    # carries the plan it produced (see scripts_v2.build_plan).
    cpp = tmp_path / 'cpp_candidates'
    cpp.mkdir(exist_ok=True)
    (cpp / 'placeholder.cpp').write_text('int x;')
    (cpp / '_pipeline_done').touch()
    return Ctx()


def test_prepare_reconverts_stale_candidates(tmp_path, monkeypatch):
    """Stale cpp_candidates (older than src/) must trigger a reconvert
    during bisect_prepare, not later — otherwise the dependency index is
    built from the outdated parse.json."""
    ctx = _ctx(tmp_path, monkeypatch)
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS}}))
    old = tmp_path / 'cpp_candidates' / 'placeholder.cpp'
    os.utime(old, (946684800, 946684800))  # 2000-01-01: older than every src/ file

    calls = []
    import types
    monkeypatch.setattr(reconcile.f2c, 'run',
                        lambda *a, **k: calls.append('f2c'))
    ctx.builder = types.SimpleNamespace(
        _regenerate_makefiles=lambda *a, **k: calls.append('regenerate'))

    assert bm.bisect_prepare(ctx) == NEXT
    assert 'f2c' in calls, \
        "stale cpp_candidates must be reconverted inside bisect_prepare"


def test_prepare_reconciles_before_index(tmp_path, monkeypatch):
    """The staleness reconcile must run before build_dependency_index, so
    the index always reflects the current parse.json."""
    ctx = _ctx(tmp_path, monkeypatch)
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS}}))

    from edd.modules import edd_mods
    calls = []
    monkeypatch.setattr(reconcile, 'ensure_current',
                        lambda ctx, **kw: calls.append('reconcile') or False)
    orig_index = edd_mods.build_dependency_index

    def spy(*a, **k):
        calls.append('index')
        return orig_index(*a, **k)

    monkeypatch.setattr(edd_mods, 'build_dependency_index', spy)
    assert bm.bisect_prepare(ctx) == NEXT
    assert calls.index('reconcile') < calls.index('index'), \
        "reconcile must run before the dependency index is built"


def test_prepare_resume_initializes_timeout_retried(tmp_path, monkeypatch):
    """--resume with an existing checkpoint must initialize the timeout
    retry bookkeeping.  The fresh-path init (``ctx.timeout_retried = set()``)
    sits below the resume early-return, so a resumed bisect never created the
    attribute — bisect_batch_classify reads it under a short-circuit that
    only fires on a pure-TIMEOUT batch, crashing hours into a run on the
    first timeout-only failure (observed: UTIL/FMT_ES14_6.f90 at 11h in)."""
    ctx = _ctx(tmp_path, monkeypatch)
    ctx.args.resume = True
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS}}))

    class Deps:
        def conversion_layers(self):
            return {}, []

        module_uses = {}
        module_to_stem = {}
        module_defs = {}

    ctx.deps = Deps()
    (tmp_path / 'bisect_ckpt.json').write_text(json.dumps(
        {'clean': [], 'suspect': ['a.f'], 'bad': [],
         'log_seq': 3, 'pending': []}))

    assert bm.bisect_prepare(ctx) == NEXT
    assert ctx.timeout_retried == set()
