"""Tests for SQLite ``bench_runs`` persistence and metric parsing."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

SCRIPTS_V2 = Path(__file__).resolve().parents[1]
if str(SCRIPTS_V2) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_V2))

from edd import bench_metrics, store as store_mod, watch as watch_mod  # noqa: E402


def test_auto_migrates_existing_db_without_bench_runs(tmp_path: Path) -> None:
    db = tmp_path / 'state.db'
    # Create a pre-bench_runs database missing the new table.
    conn = sqlite3.connect(str(db))
    conn.execute('CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
    conn.execute('INSERT INTO meta VALUES ("schema_version", "1")')
    conn.execute('CREATE TABLE bisect_state (corpus TEXT PRIMARY KEY)')
    conn.commit()
    conn.close()

    with store_mod.Store(db) as s:
        row_id = s.bench_runs.record(
            'build_prima', 'origin', 'fortran', ok=True,
            passed=20, failed=0, total=20, cpu_seconds=0.40,
        )
        assert row_id >= 1
        latest = s.bench_runs.latest('build_prima', stage='origin')
        assert latest is not None
        assert latest['cpu_seconds'] == 0.40


def test_parse_bench_out_and_ctest_cost_data_with_ratio(tmp_path: Path) -> None:
    db = tmp_path / 'state.db'
    orig_dir = tmp_path / 'origin_release'
    curr_dir = tmp_path / 'curr'
    for d, vals in (
        (orig_dir, [('Test01', 10.0), ('Test02', 40.0)]),
        (curr_dir, [('Test01', 12.0), ('Test02', 53.0)]),
    ):
        cd = d / 'build' / 'Testing' / 'Temporary'
        cd.mkdir(parents=True)
        (cd / 'CTestCostData.txt').write_text(
            '\n'.join(f'{name} 1 {sec}' for name, sec in vals) + '\n',
            encoding='utf-8',
        )

    rid_o = bench_metrics.record_bench_run(
        db,
        corpus='build_njoy2016',
        stage='origin',
        side='fortran',
        ok=True,
        build_dir=orig_dir,
        wall_seconds=45.0,
        git_commit='abc1234',
    )
    assert rid_o is not None

    bench_out = (
        'PASS Test01 (12.0s)\n'
        'PASS Test02 (53.0s)\n'
        'PASS: 2, FAIL: 0, TOTAL: 2\n'
        'Benchmark Total CPU time: 65.000s\n'
    )
    rid_c = bench_metrics.record_bench_run(
        db,
        corpus='build_njoy2016',
        stage='baseline',
        side='cpp',
        ok=True,
        bench_out=bench_out,
        build_dir=curr_dir,
        wall_seconds=55.0,
        git_commit='abc1234',
        n_cpp_stems=39,
        n_total_stems=39,
    )
    assert rid_c is not None

    with store_mod.Store(db) as s:
        s.corpus.ensure('build_njoy2016', target_dir=str(tmp_path))
        latest = s.bench_runs.latest('build_njoy2016', stage='baseline', side='cpp')
        assert latest is not None
        assert latest['passed'] == 2
        assert latest['total'] == 2
        assert latest['cpu_seconds'] == 65.0
        assert latest['case_sum_seconds'] == 65.0
        assert latest['origin_cpu_seconds'] == 50.0
        assert latest['ratio'] == 1.3
        assert latest['cases'] == {'Test01': 12.0, 'Test02': 53.0}

    snap = watch_mod.collect_snapshot(db)
    txt = watch_mod.render_status_text(snap)
    assert 'bench[baseline]=2/2 PASS 65.0s (1.30x)' in txt


def test_parse_bench_metrics_flags_ctest_count_mismatch(tmp_path: Path) -> None:
    build_dir = tmp_path / 'curr'
    cd = build_dir / 'build' / 'Testing' / 'Temporary'
    cd.mkdir(parents=True)
    # Only 1 test recorded in CTestCostData.txt while bench_out claims 2/2.
    (cd / 'CTestCostData.txt').write_text('Test01 1 12.0\n', encoding='utf-8')
    bench_out = (
        'PASS Test01 (12.0s)\n'
        'PASS Test02 (53.0s)\n'
        'PASS: 2, FAIL: 0, TOTAL: 2\n'
    )
    metrics = bench_metrics.parse_bench_metrics(bench_out, build_dir)
    assert metrics['total'] == 2
    assert metrics['ctest_cases_count'] == 1
    assert metrics['count_mismatch'] is True
    assert metrics['cases'] == {'Test01': 12.0, 'Test02': 53.0}


def test_u_edd_ensure_origin_records_only_bench_wall_seconds(tmp_path: Path, monkeypatch) -> None:
    """u_edd_ensure_origin must exclude build time from bench_runs.wall_seconds
    and record build_wall_seconds + bench_wall_seconds separately in events."""
    from types import SimpleNamespace
    from orch import edd_activities
    from orch.edd_types import EddEnsureOriginInput

    db = tmp_path / 'state.db'
    origin_dir = tmp_path / 'origin_release'
    cd = origin_dir / 'build' / 'Testing' / 'Temporary'
    cd.mkdir(parents=True)
    (cd / 'CTestCostData.txt').write_text('CaseA 1 10.0\nCaseB 1 20.0\n', encoding='utf-8')

    fake_ctx = SimpleNamespace(
        origin_dir=origin_dir,
        target_dir=tmp_path,
        cfg={'target_dir': str(tmp_path)},
    )
    monkeypatch.setattr(
        edd_activities,
        '_build_ctx',
        lambda **_kw: (fake_ctx, tmp_path, db, 'demo'),
    )
    monkeypatch.setattr(edd_activities, '_compute_origin_fingerprint', lambda *_a: 'fp123')
    monkeypatch.setattr(edd_activities.bench, 'origin_ready', lambda *_a, **_kw: False)

    def _fake_ensure_origin(ctx, mode='debug', timeout=1800, *, timings=None):
        if timings is not None:
            timings['build_wall_seconds'] = 191.0
            timings['bench_wall_seconds'] = 297.0
        return True

    monkeypatch.setattr(edd_activities.bench, 'ensure_origin', _fake_ensure_origin)

    res = edd_activities.u_edd_ensure_origin(
        EddEnsureOriginInput(
            config_path=str(tmp_path / 'cfg.json'),
            repo_root=str(tmp_path),
            db_path=str(db),
            corpus='demo',
            mode='release',
        )
    )
    assert res.ok is True

    with store_mod.Store(db) as s:
        row = s.bench_runs.latest('demo', stage='origin', side='fortran')
        assert row is not None
        assert row['wall_seconds'] == 297.0
        assert row['case_sum_seconds'] == 30.0
        ev = s.conn.execute(
            "SELECT data_json FROM events WHERE kind = 'edd.ensure_origin' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert ev is not None
        import json
        payload = json.loads(ev['data_json'])
        assert payload['build_wall_seconds'] == 191.0
        assert payload['bench_wall_seconds'] == 297.0

