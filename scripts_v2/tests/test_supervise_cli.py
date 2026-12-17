"""Tests for `alforce_cli.py supervise --discover` and `webprogress.discover_supervise_corpora`."""

from __future__ import annotations

import json
import sys
from pathlib import Path

_SCRIPTS_V2 = Path(__file__).resolve().parents[1]
if str(_SCRIPTS_V2) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_V2))

from edd import state as st  # noqa: E402
from edd import store, webprogress  # noqa: E402


def test_discover_supervise_corpora_from_db_without_f2c_state(tmp_path: Path) -> None:
    repo = tmp_path / 'repo'
    src_dir = repo / 'corpus_src'
    src_dir.mkdir(parents=True)
    (src_dir / 'a.f90').write_text('program a\nend program\n', encoding='utf-8')
    (src_dir / 'b.f90').write_text('subroutine b\n  integer :: x\nend subroutine\n', encoding='utf-8')

    build_dir = repo / 'build_demo'
    build_dir.mkdir(parents=True)
    (build_dir / 'progress_graph.json').write_text(json.dumps({
        'total': 2,
        'mode': 'target',
        'layers': [['a.f90', 'b.f90']],
        'producers': {},
        'edges': [],
    }), encoding='utf-8')

    cfg_dir = repo / 'configs'
    cfg_dir.mkdir(parents=True)
    (cfg_dir / 'f2c_demo.json').write_text(json.dumps({
        'target_dir': str(build_dir),
        'corpus_root': str(src_dir),
    }), encoding='utf-8')

    db_path = repo / '.alforce' / 'state.db'
    with store.Store(db_path) as s:
        s.stems.replace_all(
            'demo',
            {'a.f90': st.STATE_PASS, 'b.f90': st.STATE_TODO},
            target_dir=str(build_dir),
        )

    assert not (build_dir / 'f2c_state.json').exists()

    cache_file = tmp_path / 'cache.json'
    rows = webprogress.discover_supervise_corpora(repo, db_path=db_path, cache_path=cache_file)
    assert len(rows) == 1
    assert rows[0]['name'] == 'demo'
    assert rows[0]['target_dir'] == str(build_dir.resolve())
    assert rows[0]['lines'] == 5
    # DB-backed progress files were refreshed atomically
    assert (build_dir / 'progress_ckpt.json').is_file()
    assert (build_dir / 'progress_events.jsonl').is_file()


def test_discover_supervise_corpora_historical_graph_fallback(tmp_path: Path) -> None:
    repo = tmp_path / 'repo'
    src_dir = repo / 'hist_src'
    src_dir.mkdir(parents=True)
    (src_dir / 'm.f90').write_text('module m\nend module\n', encoding='utf-8')

    build_dir = repo / 'build_hist'
    build_dir.mkdir(parents=True)
    (build_dir / 'progress_graph.json').write_text(json.dumps({
        'total': 1,
        'mode': 'all_cpp',
        'layers': [['m.f90']],
        'producers': {},
        'edges': [],
    }), encoding='utf-8')

    cfg_dir = repo / 'configs'
    cfg_dir.mkdir(parents=True)
    (cfg_dir / 'f2c_hist.json').write_text(json.dumps({
        'tree_root': str(build_dir),
        'corpus_root': str(src_dir),
    }), encoding='utf-8')

    db_path = repo / '.alforce' / 'state.db'
    with store.Store(db_path):
        pass

    rows = webprogress.discover_supervise_corpora(repo, db_path=db_path, cache_path=None)
    assert len(rows) == 1
    assert rows[0]['name'] == 'hist'
    assert rows[0]['lines'] == 2
