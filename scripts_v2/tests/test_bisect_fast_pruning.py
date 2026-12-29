"""Regression tests for bisect duplicate-layer elimination and focused split pre-probing."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from edd import store as store_mod
from edd.modules import bisect_mods
from orch import bisect_activities as ba
from orch.bisect_types import BisectBatchBenchClassifyInput


def test_bisect_layer_start_skips_already_clean_and_bad_stems():
    """Popping layer_queue must never re-enqueue stems already in clean or bad."""
    events: list[dict] = []
    ctx = SimpleNamespace(
        batch_queue=[],
        batch_meta=[],
        layer_queue=[
            (4, ['a.f90', 'b.f90']),
            (5, ['b.f90', 'c.f90', 'd.f90']),
        ],
        clean={'a.f90', 'b.f90'},
        bad={'d.f90'},
        stem_status={'a.f90': 'PASS', 'b.f90': 'PASS', 'c.f90': 'TODO', 'd.f90': 'F2C_FAIL'},
        deps=SimpleNamespace(producer_ready=lambda k, statuses: True),
        args=SimpleNamespace(batches=2),
        cur_layer=None,
    )
    orig_emit = bisect_mods._emit_event
    bisect_mods._emit_event = lambda _c, ev: events.append(ev)
    try:
        bisect_mods.bisect_layer_start(ctx)
    finally:
        bisect_mods._emit_event = orig_emit

    # Layer 4 was entirely clean and skipped; Layer 5 only queues remaining c.f90.
    assert ctx.cur_layer == 5
    assert [b for b, _, _ in ctx.batch_queue] == [['c.f90']]


def test_rebuild_remaining_layer_queue_excludes_batch_queue_clean_and_bad(monkeypatch):
    """After-fix layer_queue rebuild excludes stems still queued in batch_queue or already done."""
    ctx = SimpleNamespace(
        batch_queue=[(['f1.f90', 'f2.f90'], 2, None), (['f3.f90'], 3, 10)],
        clean={'f0.f90'},
        bad={'fb.f90'},
    )
    monkeypatch.setattr(
        bisect_mods,
        '_build_layer_queue',
        lambda _c: [
            (1, ['f0.f90', 'f1.f90', 'f2.f90', 'f3.f90', 'fb.f90']),
            (2, ['f3.f90', 'f4.f90']),
        ],
    )
    rebuilt = ba._rebuild_remaining_layer_queue(ctx)
    assert rebuilt == [(2, ['f4.f90'])]


def test_extract_failed_test_names_parses_real_ids_and_skips_suite():
    summary = (
        'FAIL AWT_YFree_WTurb (reported ***Failed) (298.2s); '
        'FAIL SWRT_YFree_VS_WTurb (reported ***Failed) (298.2s); '
        'TIMEOUT SlowCase (300.1s); '
        'FAIL suite (assertions[0].failed is 2, required to be zero) (0.0s); '
        'FAIL AWT_YFree_WTurb (duplicate) (1.0s)'
    )
    assert ba._extract_failed_test_names(summary) == [
        'AWT_YFree_WTurb',
        'SWRT_YFree_VS_WTurb',
        'SlowCase',
    ]
    assert ba._extract_failed_test_names('DIFF (unknown)') == []


def test_batch_bench_classify_focus_probe_short_circuits_fail_and_verifies_full_on_pass(
    monkeypatch, tmp_path: Path
):
    """Focused pre-probe skips full suite when it fails, but ALWAYS runs full suite before PASS."""
    db_path = tmp_path / 'state.db'
    with store_mod.Store(db_path):
        pass

    calls: list[tuple[list[str] | None, bool]] = []

    def _make_ctx(batch: list[str]):
        return SimpleNamespace(
            cfg={},
            origin_dir=tmp_path,
            build_curr=tmp_path,
            db_path=db_path,
            corpus_name='demo',
            target_dir=tmp_path,
            root=tmp_path,
            clean=set(),
            suspect=list(batch),
            bad=set(),
            pending=[],
            batch_queue=[(list(batch), 2, 1)],
            batch_meta=[{
                'parent_unit_key': 'p',
                'retest_anchor_uk': '',
                'layer': 1,
                'layer_total': len(batch),
                'slice_start': 1,
                'slice_end': len(batch),
                'split_depth': 1,
                'is_retest': False,
                'focus_tests': ['t_bad'],
            }],
            layer_queue=[],
            timeout_retried=set(),
            cur_converted=set(batch),
            bisect_log_seq=2,
            all_cpp_probe_passed=False,
            stem_status={k: 'TODO' for k in batch},
            bisect_log_dir=tmp_path,
        )

    monkeypatch.setattr(ba, '_resolve_repo_root', lambda _r: tmp_path)
    monkeypatch.setattr(ba, 'src_tree_hash', lambda _r, _p: 'abc')
    monkeypatch.setattr(ba, '_persist_bisect_state', lambda *a, **k: None)
    monkeypatch.setattr(bisect_mods, '_emit_event', lambda *a, **k: None)
    monkeypatch.setattr(bisect_mods, '_save_state', lambda *a, **k: None)
    monkeypatch.setattr(bisect_mods, '_batch_stems_verified', lambda *a, **k: True)

    # Case 1: focused pre-probe FAILS -> splits immediately without calling full suite.
    ctx1 = _make_ctx(['a.f90', 'b.f90'])
    monkeypatch.setattr(ba, '_build_ctx', lambda **_k: (ctx1, 'demo', db_path))

    def fake_bench_fail(_ctx, *, keep_going=False, only=None, record_metrics=True):
        calls.append((only, record_metrics))
        return 'FAIL t_bad (reported ***Failed) (1.2s)\nPASS: 0, FAIL: 1, TOTAL: 1\n', 'FAIL t_bad (reported ***Failed) (1.2s)', 1.2

    monkeypatch.setattr(ba, '_run_bench_only', fake_bench_fail)
    res1 = ba.u_bisect_batch_bench_classify(
        BisectBatchBenchClassifyInput(
            repo_root=str(tmp_path),
            db_path=str(db_path),
            corpus='demo',
            batch=['a.f90', 'b.f90'],
            batch_size=2,
            batch_level=2,
            cur_layer=1,
            cur_seq=2,
            build_ok=True,
            focus_tests=['t_bad'],
        )
    )
    assert res1.outcome == 'SPLIT'
    assert calls == [(['t_bad'], False)]
    assert all(m['focus_tests'] == ['t_bad'] for m in ctx1.batch_meta)

    # Case 2: focused pre-probe PASSES -> MUST also run full suite (only=None, record_metrics=True) before PASS.
    calls.clear()
    ctx2 = _make_ctx(['a.f90'])
    monkeypatch.setattr(ba, '_build_ctx', lambda **_k: (ctx2, 'demo', db_path))

    def fake_bench_pass(_ctx, *, keep_going=False, only=None, record_metrics=True):
        calls.append((only, record_metrics))
        return 'PASS t_bad (1.0s)\nPASS: 1, FAIL: 0, TOTAL: 1\n', '', 1.0

    monkeypatch.setattr(ba, '_run_bench_only', fake_bench_pass)
    res2 = ba.u_bisect_batch_bench_classify(
        BisectBatchBenchClassifyInput(
            repo_root=str(tmp_path),
            db_path=str(db_path),
            corpus='demo',
            batch=['a.f90'],
            batch_size=2,
            batch_level=2,
            cur_layer=1,
            cur_seq=3,
            build_ok=True,
            focus_tests=['t_bad'],
        )
    )
    assert res2.outcome == 'PASS'
    assert calls == [(['t_bad'], False), (None, True)]
