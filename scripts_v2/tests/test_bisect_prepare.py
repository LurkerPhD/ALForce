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

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.modules import bisect_mods as bm  # noqa: E402
from edd.mod import NEXT  # noqa: E402
from edd import reconcile  # noqa: E402
from edd import state as st  # noqa: E402


def _ctx(tmp_path, monkeypatch):
    from edd.modules import edd_mods

    class Args:
        target = None
        suspect = None
        batches = 4
        resume = False

    class Ctx:
        target_dir = tmp_path
        state_path = tmp_path / 'f2c_state.json'
        cpp_candidates = tmp_path / 'cpp_candidates'
        build_curr = tmp_path / 'curr'
        args = Args()
        cfg = {'source_dirs': [tmp_path]}
        stem_status = {}
        fflags = []
        cxxflags = []

        def pass_wip_set(self):
            return {s for s, v in self.stem_status.items()
                    if v in ('PASS', 'WIP')}

    import types
    fake_cp = types.SimpleNamespace(scan_sources=lambda *a: [],
                                    build_stem_map=lambda *a: {})
    monkeypatch.setattr(edd_mods, 'convert_project', fake_cp)
    cpp = tmp_path / 'cpp_candidates'
    cpp.mkdir(exist_ok=True)
    (cpp / 'placeholder.cpp').write_text('int x;')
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
    monkeypatch.setattr(reconcile, 'check_and_reconcile',
                        lambda ctx: calls.append('reconcile') or False)
    orig_index = edd_mods.build_dependency_index

    def spy(*a, **k):
        calls.append('index')
        return orig_index(*a, **k)

    monkeypatch.setattr(edd_mods, 'build_dependency_index', spy)
    assert bm.bisect_prepare(ctx) == NEXT
    assert calls.index('reconcile') < calls.index('index'), \
        "reconcile must run before the dependency index is built"
