"""Tests for find_bad_apples --target state filtering (edd/modules/bisect_mods.py).

The suspect set is selected from f2c_state.json stems whose state is in the
--target list (default PASS, preserving the historical behavior).  --suspect
keys still override --target entirely.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.modules import bisect_mods as bm  # noqa: E402
from edd.mod import ABORT, NEXT  # noqa: E402


def _ctx(tmp_path, monkeypatch, states=None, suspect=None, bfs=False,
         resume=False):
    class Args:
        def __init__(self):
            self.target = states
            self.suspect = suspect
            self.bfs = bfs
            self.batches = 4
            self.resume = resume

    class Ctx:
        target_dir = tmp_path
        state_path = tmp_path / 'f2c_state.json'
        args = Args()
        cfg = {'source_dirs': [tmp_path]}
        stem_status = {}

    import types
    fake_cp = types.SimpleNamespace(scan_sources=lambda *a: [],
                                    build_stem_map=lambda *a: {})
    monkeypatch.setitem(sys.modules, 'convert_project', fake_cp)
    ctx = Ctx()
    return ctx


def test_target_default_pass(tmp_path, monkeypatch):
    """Default (no --target) keeps historical behavior: suspect = all PASS."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO,
                         'c.f': st.STATE_DIFF, 'd.f': st.STATE_PASS}}))
    ctx = _ctx(tmp_path, monkeypatch)
    assert bm.bisect_prepare(ctx) == NEXT
    assert sorted(ctx.suspect) == ['a.f', 'd.f']


def test_target_todo(tmp_path, monkeypatch):
    """--target TODO selects only TODO stems."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO,
                         'c.f': st.STATE_DIFF, 'd.f': st.STATE_TODO}}))
    ctx = _ctx(tmp_path, monkeypatch, states=['TODO'])
    assert bm.bisect_prepare(ctx) == NEXT
    assert sorted(ctx.suspect) == ['b.f', 'd.f']


def test_target_build_fail_and_diff(tmp_path, monkeypatch):
    """Multiple states can be combined: BUILD_FAIL + DIFF."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_BUILD,
                         'c.f': st.STATE_DIFF, 'd.f': st.STATE_TIMEOUT}}))
    ctx = _ctx(tmp_path, monkeypatch, states=['BUILD_FAIL', 'DIFF'])
    assert bm.bisect_prepare(ctx) == NEXT
    assert sorted(ctx.suspect) == ['b.f', 'c.f']


def test_target_normalizes_case_and_alias(tmp_path, monkeypatch):
    """State names are case/underscore-insensitive; FAIL aliases BUILD_FAIL."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_BUILD,
                         'c.f': st.STATE_DIFF, 'd.f': st.STATE_TODO}}))
    ctx = _ctx(tmp_path, monkeypatch, states=['build_fail', 'diff'])
    assert bm.bisect_prepare(ctx) == NEXT
    assert sorted(ctx.suspect) == ['b.f', 'c.f']


def test_target_suspect_overrides(tmp_path, monkeypatch):
    """Explicit --suspect keys win over --target filtering."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO}}))
    ctx = _ctx(tmp_path, monkeypatch, states=['PASS'], suspect=['b.f'])
    assert bm.bisect_prepare(ctx) == NEXT
    assert ctx.suspect == ['b.f']


def test_target_unknown_ignored(tmp_path, monkeypatch):
    """Unknown state names are dropped; empty result falls back to PASS."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO}}))
    ctx = _ctx(tmp_path, monkeypatch, states=['NOPE'])
    assert bm.bisect_prepare(ctx) == NEXT
    assert sorted(ctx.suspect) == ['a.f']


# ── --resume × --target conflict ──────────────────────────────
def test_resume_with_nondefault_target_aborts(tmp_path, monkeypatch):
    """--resume restores suspect from the checkpoint; a non-default --target
    would be silently ignored, so it must be rejected explicitly."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO}}))
    (tmp_path / 'bisect_ckpt.json').write_text(json.dumps(
        {'clean': ['a.f'], 'suspect': ['b.f'], 'bad': [],
         'log_seq': 3, 'pending': []}))
    ctx = _ctx(tmp_path, monkeypatch, states=['TODO'], resume=True)
    assert bm.bisect_prepare(ctx) == ABORT


def test_resume_with_default_target_ok(tmp_path, monkeypatch):
    """--resume with default --target (PASS) is not a conflict: it matches
    what the checkpoint was bisecting."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO}}))
    (tmp_path / 'bisect_ckpt.json').write_text(json.dumps(
        {'clean': ['a.f'], 'suspect': ['b.f'], 'bad': [],
         'log_seq': 3, 'pending': []}))
    ctx = _ctx(tmp_path, monkeypatch, states=['PASS'], resume=True)
    assert bm.bisect_prepare(ctx) == NEXT
    assert ctx.suspect == ['b.f']


def test_resume_no_checkpoint_with_target_ok(tmp_path, monkeypatch):
    """--resume with a non-default --target and NO checkpoint is fine: there
    is nothing to resume, so the normal target filter applies."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO}}))
    ctx = _ctx(tmp_path, monkeypatch, states=['TODO'], resume=True)
    assert bm.bisect_prepare(ctx) == NEXT
    assert sorted(ctx.suspect) == ['b.f']
