"""Unit tests for reconciling stale ``bisect_state.bad`` entries."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from edd import state as st  # noqa: E402
from edd import store  # noqa: E402
from orch import bisect_activities  # noqa: E402
from orch.bisect_types import BisectAfterFixInput, BisectPrepareInput  # noqa: E402


def _make_ctx(tmp_path: Path, stem_status: dict[str, str]) -> SimpleNamespace:
    target_dir = tmp_path / 'build_demo'
    target_dir.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(
        target_dir=target_dir,
        state_path=target_dir / 'f2c_state.json',
        stem_status=dict(stem_status),
        deps=object(),
        stem_line_counts={},
        bisect_log_dir=target_dir / 'bisect_logs',
        clean=set(),
        suspect=[],
        bad=set(),
        pending=[],
        batch_queue=[],
        layer_queue=[],
        timeout_retried=set(),
        cur_converted=None,
        bisect_log_seq=0,
        all_cpp_probe_passed=False,
    )


def _seed_bisect(db_path: Path, corpus: str, *, clean=(), suspect=(), bad=(), layer_queue=()):
    with store.Store(db_path) as s:
        s.bisect.save(
            corpus,
            {
                'clean': set(clean),
                'suspect': list(suspect),
                'bad': set(bad),
                'pending': [],
                'batch_queue': [],
                'layer_queue': list(layer_queue),
                'timeout_retried': set(),
                'cur_converted': None,
                'bisect_log_seq': 10,
                'all_cpp_probe_passed': False,
            },
        )


def test_prepare_resume_requeues_stale_bad_stem_and_rebuilds_layers(tmp_path: Path, monkeypatch):
    db_path = tmp_path / 'state.db'
    corpus = 'demo'
    _seed_bisect(
        db_path,
        corpus,
        clean={'src/clean.f90'},
        suspect=['src/b.f90'],
        bad={'src/a.f90', 'src/clean.f90'},
        layer_queue=[],
    )
    fake_ctx = _make_ctx(
        tmp_path,
        {
            'src/clean.f90': st.STATE_PASS,
            'src/a.f90': st.STATE_TODO,
            'src/b.f90': st.STATE_TODO,
        },
    )
    rebuilt: list[list[str]] = []

    def fake_build_layer_queue(ctx):
        rebuilt.append(sorted(ctx.suspect))
        return [(0, sorted(ctx.suspect))]

    monkeypatch.setattr(bisect_activities.CtxShim, 'from_config', lambda *a, **k: fake_ctx)
    monkeypatch.setattr(bisect_activities, '_ensure_deps_and_line_counts', lambda ctx: None)
    monkeypatch.setattr(bisect_activities.bisect_mods, '_build_layer_queue', fake_build_layer_queue)

    res = bisect_activities.u_bisect_prepare(
        BisectPrepareInput(
            repo_root=str(tmp_path),
            db_path=str(db_path),
            corpus=corpus,
            resume=True,
        )
    )
    assert res.ok is True
    assert res.resume_mode is True
    assert rebuilt == [['src/a.f90', 'src/b.f90']]
    with store.Store(db_path) as s:
        saved = s.bisect.load(corpus)
    assert saved is not None
    assert saved['bad'] == set()
    assert 'src/a.f90' in saved['suspect']
    assert 'src/clean.f90' not in saved['suspect']
    assert saved['layer_queue'] == [(0, ['src/a.f90', 'src/b.f90'])]


def test_prepare_resume_keeps_genuine_f2c_fail_in_bad(tmp_path: Path, monkeypatch):
    db_path = tmp_path / 'state.db'
    corpus = 'demo'
    _seed_bisect(
        db_path,
        corpus,
        clean=set(),
        suspect=['src/b.f90'],
        bad={'src/a.f90'},
        layer_queue=[(0, ['src/b.f90'])],
    )
    fake_ctx = _make_ctx(
        tmp_path,
        {
            'src/a.f90': st.STATE_F2C_FAIL,
            'src/b.f90': st.STATE_TODO,
        },
    )
    monkeypatch.setattr(bisect_activities.CtxShim, 'from_config', lambda *a, **k: fake_ctx)
    monkeypatch.setattr(bisect_activities, '_ensure_deps_and_line_counts', lambda ctx: None)
    monkeypatch.setattr(
        bisect_activities.bisect_mods,
        '_build_layer_queue',
        lambda ctx: [(0, sorted(ctx.suspect))],
    )

    res = bisect_activities.u_bisect_prepare(
        BisectPrepareInput(
            repo_root=str(tmp_path),
            db_path=str(db_path),
            corpus=corpus,
            resume=True,
        )
    )
    assert res.ok is True
    with store.Store(db_path) as s:
        saved = s.bisect.load(corpus)
    assert saved is not None
    assert saved['bad'] == {'src/a.f90'}
    assert saved['suspect'] == ['src/b.f90']


def test_after_fix_done_and_retry_discard_key_from_bad(tmp_path: Path, monkeypatch):
    for outcome in ('done', 'retry'):
        sub = tmp_path / outcome
        sub.mkdir()
        db_path = sub / 'state.db'
        corpus = 'demo'
        _seed_bisect(
            db_path,
            corpus,
            clean=set(),
            suspect=[],
            bad={'src/main.f90'},
            layer_queue=[],
        )
        fake_ctx = _make_ctx(sub, {'src/main.f90': st.STATE_TODO})
        monkeypatch.setattr(bisect_activities.CtxShim, 'from_config', lambda *a, _c=fake_ctx, **k: _c)
        monkeypatch.setattr(
            bisect_activities.edd_mods,
            'build_dependency_index',
            lambda ctx: ([], {}),
        )
        monkeypatch.setattr(bisect_activities.bisect_mods, '_build_line_counts', lambda *a, **k: {})
        monkeypatch.setattr(bisect_activities.bisect_mods, '_emit_event', lambda *a, **k: None)
        monkeypatch.setattr(
            bisect_activities.bisect_mods,
            '_build_layer_queue',
            lambda ctx: [(0, list(ctx.suspect))],
        )

        res = bisect_activities.u_bisect_after_fix(
            BisectAfterFixInput(
                repo_root=str(sub),
                db_path=str(db_path),
                corpus=corpus,
                key='src/main.f90',
                fix_outcome=outcome,
                batch_level=6,
                cur_seq=31,
            )
        )
        assert res.ok is True
        assert res.bad_count == 0
        assert res.suspect_count == 1
        with store.Store(db_path) as s:
            saved = s.bisect.load(corpus)
        assert saved is not None
        assert saved['bad'] == set()
        assert saved['suspect'] == ['src/main.f90']
