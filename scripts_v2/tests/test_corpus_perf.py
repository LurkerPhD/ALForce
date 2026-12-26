"""Paired Fortran / C++ performance summary and the bench_runs ratio rules."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

SCRIPTS_V2 = Path(__file__).resolve().parents[1]
if str(SCRIPTS_V2) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_V2))

import corpus_perf  # noqa: E402
from edd import bench_metrics, store as store_mod  # noqa: E402


def _run(cases: dict[str, float], *, cpu: float | None = None, rss: int | None = None,
         ok: bool = True, perf: dict[str, float] | None = None) -> dict[str, Any]:
    return {
        'ok': ok, 'failed': 0 if ok else 1, 'cases': dict(cases),
        'cpu_seconds': cpu if cpu is not None else sum(cases.values()),
        'peak_rss_kb': rss, 'perf': perf,
    }


FORT = {'a': 10.0, 'b': 5.0, 'c': 1.0, 'tiny': 0.01}
CPP = {'a': 12.0, 'b': 5.0, 'c': 4.0, 'tiny': 0.50}


def test_summary_reports_total_per_case_and_memory() -> None:
    s = bench_metrics.compute_paired_perf_summary(
        [_run(FORT, rss=1000), _run(FORT, rss=1100), _run(FORT, rss=1000)],
        [_run(CPP, rss=2000), _run(CPP, rss=2400), _run(CPP, rss=2000)],
    )
    assert s['valid']
    assert s['weighted_cpu_ratio'] == (sum(CPP.values()) / sum(FORT.values()))
    # `tiny` is below the 50 ms floor in Fortran: excluded, not averaged in.
    assert s['n_effective_cases'] == 3 and s['n_short_cases'] == 1
    assert abs(s['geomean_ratio'] - (1.2 * 1.0 * 4.0) ** (1 / 3)) < 1e-9
    assert s['max_ratio'] == 4.0
    assert s['top_slow_cases'][0]['case'] == 'c'
    assert s['peak_rss_kb_fortran'] == 1100 and s['peak_rss_kb_cpp'] == 2400
    assert abs(s['peak_rss_ratio'] - 2400 / 1100) < 1e-9
    assert s['perf_stat'] is None


def test_a_slow_case_is_visible_when_the_total_is_flat() -> None:
    fort = {f'k{i}': 2.0 for i in range(20)} | {'hot': 2.0}
    cpp = {f'k{i}': 1.9 for i in range(20)} | {'hot': 20.0}
    s = bench_metrics.compute_paired_perf_summary([_run(fort)], [_run(cpp)])
    assert s['weighted_cpu_ratio'] < 1.4  # the total alone looks acceptable
    assert s['max_ratio'] == 10.0 and s['top_slow_cases'][0]['case'] == 'hot'


def test_different_case_sets_give_no_ratio() -> None:
    s = bench_metrics.compute_paired_perf_summary(
        [_run({'a': 1.0, 'b': 1.0})], [_run({'a': 1.0, 'b': 1.0, 'c': 1.0})])
    assert not s['valid'] and 'case sets' in s['invalid_reason']
    assert 'weighted_cpu_ratio' not in s


def test_a_failed_run_gives_no_ratio() -> None:
    s = bench_metrics.compute_paired_perf_summary(
        [_run(FORT)], [_run(CPP, ok=False)])
    assert not s['valid'] and 'did not pass' in s['invalid_reason']


def test_non_overlapping_ranges_and_noise_band() -> None:
    same = {'a': 10.0}
    s = bench_metrics.compute_paired_perf_summary(
        [_run(same, cpu=10.0), _run(same, cpu=10.2)],
        [_run(same, cpu=10.1), _run(same, cpu=10.3)],
    )
    assert not s['non_overlapping'] and s['within_noise']
    s = bench_metrics.compute_paired_perf_summary(
        [_run(same, cpu=10.0), _run(same, cpu=10.1)],
        [_run(same, cpu=12.0), _run(same, cpu=12.1)],
    )
    assert s['non_overlapping'] and not s['within_noise']


def test_hardware_counter_ratios() -> None:
    f = {'instructions': 1000.0, 'cycles': 500.0, 'branch_misses': 10.0, 'cache_misses': 20.0}
    c = {'instructions': 1500.0, 'cycles': 900.0, 'branch_misses': 30.0, 'cache_misses': 20.0}
    s = bench_metrics.compute_paired_perf_summary(
        [_run(FORT, perf=f)], [_run(CPP, perf=c)])
    p = s['perf_stat']
    assert p['instructions_ratio'] == 1.5 and p['cycles_ratio'] == 1.8
    assert p['ipc_fortran'] == 2.0 and p['ipc_cpp'] == 1500.0 / 900.0
    assert p['branch_miss_ratio'] == 3.0 and p['cache_miss_ratio'] == 1.0


def test_build_parity_requires_same_optimization_and_alignment() -> None:
    ok = corpus_perf.check_build_parity(
        '-O2 -fno-automatic -falign-functions=64', '-O2 -falign-functions=64')
    assert ok == []
    bad = corpus_perf.check_build_parity('-O0 -g', '-O2')
    assert any('optimization level differs' in p for p in bad)
    assert sum('lack' in p for p in bad) == 2
    # The last -O wins, as in the compiler.
    assert corpus_perf.check_build_parity(
        '-O0 -O2 -falign-functions=64', '-O2 -falign-functions=64') == []
    # Unoptimized -O0 on both sides must still be flagged as a parity problem.
    unopt = corpus_perf.check_build_parity(
        '-O0 -g -falign-functions=64', '-O0 -g -falign-functions=64')
    assert any('unoptimized' in p for p in unopt)


def test_effective_flags_inspects_real_build_ninja(tmp_path: Path) -> None:
    from types import SimpleNamespace

    origin = tmp_path / 'origin_release'
    curr = tmp_path / 'curr'
    (origin / 'build').mkdir(parents=True)
    (curr / 'build').mkdir(parents=True)
    (origin / 'build' / 'build.ninja').write_text(
        '  COMMAND = gfortran -g -w -c a.f -o a.o\n', encoding='utf-8',
    )
    (curr / 'build' / 'build.ninja').write_text(
        '  COMMAND = g++ -O2 -falign-functions=64 -c a.cpp -o a.cpp.o\n',
        encoding='utf-8',
    )
    ctx = SimpleNamespace(
        origin_dir=origin,
        build_curr=curr,
        fflags='-O2 -fno-automatic',
        cxxflags='-O2',
        builder=SimpleNamespace(layout=SimpleNamespace(policy_flags=('-falign-functions=64',))),
    )
    fflags, cxxflags = corpus_perf.effective_flags(ctx)
    assert '-O0' in fflags and '-falign-functions=64' not in fflags
    assert '-O2' in cxxflags and '-falign-functions=64' in cxxflags
    probs = corpus_perf.check_build_parity(fflags, cxxflags)
    assert any('optimization level differs' in p for p in probs)
    assert any('Fortran flags lack -falign-functions=64' in p for p in probs)


def test_perf_stat_csv_is_parsed() -> None:
    err = (
        '1234,,instructions:u,100,100.00,,\n'
        '567,,cycles:u,100,100.00,,\n'
        '<not counted>,,branch-misses:u,0,0.00,,\n'
        '89,,cache-misses:u,100,100.00,,\n'
    )
    got = corpus_perf._parse_perf_stat(err)
    assert got == {'instructions': 1234.0, 'cycles': 567.0, 'cache_misses': 89.0}


def test_report_refuses_a_ratio_for_an_invalid_summary() -> None:
    meta = {
        'corpus': 'demo', 'mode': 'release', 'parity_problems': [], 'fflags': '-O2',
        'cxxflags': '-O2', 'omp_threads': 1, 'pairs': 3, 'warmup': 1, 'cpu_pin': '',
    }
    txt = corpus_perf.render_markdown(
        {'valid': False, 'invalid_reason': 'runs executed different case sets'}, meta)
    assert 'INVALID' in txt and 'x**' not in txt


# ── bench_runs: a ratio is only recorded for the same quantity on both sides ──

def _db(tmp_path: Path) -> Path:
    return tmp_path / 'state.db'


def test_ratio_is_not_computed_against_an_origin_wall_time(tmp_path: Path) -> None:
    db = _db(tmp_path)
    with store_mod.Store(db) as s:
        # The reference row only carries the time it took to *prepare* it.
        s.bench_runs.record('mystran', 'origin', 'fortran', ok=True, wall_seconds=0.04)
        s.bench_runs.record(
            'mystran', 'baseline', 'cpp', ok=True, passed=3, total=3,
            cpu_seconds=55.75, wall_seconds=60.0, case_sum_seconds=5.8,
            cases={'a': 5.0, 'b': 0.8},
        )
        row = s.bench_runs.latest('mystran', stage='baseline', side='cpp')
    assert row is not None and row['ratio'] is None and row['origin_cpu_seconds'] is None


def test_ratio_requires_the_same_case_set(tmp_path: Path) -> None:
    db = _db(tmp_path)
    with store_mod.Store(db) as s:
        s.bench_runs.record(
            'dftd4', 'origin', 'fortran', ok=True, total=2,
            case_sum_seconds=1000.0, cases={'a': 600.0, 'b': 400.0})
        s.bench_runs.record(
            'dftd4', 'baseline', 'cpp', ok=True, total=3,
            case_sum_seconds=26.0, cases={'a': 20.0, 'b': 5.0, 'c': 1.0})
        row = s.bench_runs.latest('dftd4', stage='baseline', side='cpp')
    assert row is not None and row['ratio'] is None


def test_ratio_uses_cpu_when_both_sides_report_it(tmp_path: Path) -> None:
    db = _db(tmp_path)
    with store_mod.Store(db) as s:
        s.bench_runs.record('lapack', 'origin', 'fortran', ok=True, cpu_seconds=100.0)
        s.bench_runs.record('lapack', 'baseline', 'cpp', ok=True, cpu_seconds=110.0)
        row = s.bench_runs.latest('lapack', stage='baseline', side='cpp')
    assert row is not None and row['ratio'] == 1.1 and row['origin_cpu_seconds'] == 100.0


def test_a_failed_run_has_no_ratio(tmp_path: Path) -> None:
    db = _db(tmp_path)
    with store_mod.Store(db) as s:
        s.bench_runs.record(
            'bspline', 'origin', 'fortran', ok=True, total=9,
            case_sum_seconds=1.3, cases={'a': 1.3})
        s.bench_runs.record(
            'bspline', 'baseline', 'cpp', ok=False, passed=1, failed=2, total=3,
            case_sum_seconds=1.1, cases={'a': 1.1})
        row = s.bench_runs.latest('bspline', stage='baseline', side='cpp')
    assert row is not None and row['ratio'] is None


# ── two-tier perf_profiles archive & extended telemetry ─────────────────────

def _rich_run(
    cases: dict[str, float],
    *,
    wall: float,
    user: float,
    sys_s: float,
    rss: int = 10000,
    majflt: int = 0,
    minflt: int = 500,
    nvcsw: int = 20,
    nivcsw: int = 3,
    ok: bool = True,
) -> dict[str, Any]:
    return {
        'ok': ok,
        'failed': 0 if ok else 1,
        'cases': dict(cases),
        'cpu_seconds': user + sys_s,
        'wall_seconds': wall,
        'user_seconds': user,
        'sys_seconds': sys_s,
        'peak_rss_kb': rss,
        'rusage': {
            'minflt': minflt,
            'majflt': majflt,
            'nvcsw': nvcsw,
            'nivcsw': nivcsw,
            'inblock': 0,
            'oublock': 0,
        },
    }


def test_perf_profiles_auto_creates_on_existing_v5_db(tmp_path: Path) -> None:
    import sqlite3

    db = tmp_path / 'v5.db'
    conn = sqlite3.connect(str(db))
    conn.execute('CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
    conn.execute('INSERT INTO meta VALUES ("schema_version", ?)', (str(store_mod.SCHEMA_VERSION),))
    conn.commit()
    conn.close()

    with store_mod.Store(db) as s:
        assert s.check() == []
        rid = s.perf_profiles.record(
            'build_mystran',
            'release',
            'simple',
            summary={
                'valid': False,
                'invalid_reason': 'build parity mismatch',
                'hygiene_warnings': ['swap in use'],
            },
            meta={'env': {'git_commit': 'abc1234', 'git_branch': 'feat', 'git_dirty': False}},
        )
        assert rid == 1
        row = s.perf_profiles.latest('mystran', profile_tier='simple')
        assert row is not None
        assert row['valid'] is False
        assert row['cpu_ratio'] is None
        assert row['invalid_reason'] == 'build parity mismatch'
        assert row['hygiene_warnings'] == ['swap in use']
        assert s.perf_profiles.latest('mystran', valid_only=True) is None
        assert s.check() == []


def test_perf_profiles_record_query_and_history_cli(tmp_path: Path, capsys: Any) -> None:
    db = tmp_path / 'state.db'
    fort = [_rich_run(FORT, wall=10.0, user=9.0, sys_s=1.0, rss=102400)]
    cpp = [_rich_run(CPP, wall=14.0, user=12.0, sys_s=1.5, rss=112640)]
    pf = [{'instructions': 1000.0, 'cycles': 500.0, 'branches': 200.0, 'branch_misses': 10.0,
           'cache_references': 100.0, 'cache_misses': 5.0, 'l1d_loads': 400.0,
           'l1d_load_misses': 20.0, 'dtlb_load_misses': 2.0, 'stalled_cycles_frontend': 50.0,
           'task_clock_ms': 10000.0, 'context_switches': 5.0, 'cpu_migrations': 1.0,
           'page_faults': 500.0}]
    pc = [{'instructions': 1200.0, 'cycles': 700.0, 'branches': 240.0, 'branch_misses': 15.0,
           'cache_references': 120.0, 'cache_misses': 8.0, 'l1d_loads': 500.0,
           'l1d_load_misses': 30.0, 'dtlb_load_misses': 4.0, 'stalled_cycles_frontend': 80.0,
           'task_clock_ms': 13500.0, 'context_switches': 7.0, 'cpu_migrations': 2.0,
           'page_faults': 600.0}]
    summary = bench_metrics.compute_paired_perf_summary(fort, cpp, perf_fort=pf, perf_cpp=pc)
    assert summary['valid']
    assert abs(summary['resources']['wall_ratio'] - 1.4) < 1e-9
    assert abs(summary['resources']['fortran']['cpu_util'] - 1.0) < 1e-9
    assert abs(summary['resources']['cpp']['cpu_util'] - (13.5 / 14.0)) < 1e-9
    assert abs(summary['resources']['fortran']['sys_pct'] - 0.1) < 1e-9
    ps = summary['perf_stat']
    assert abs(ps['branch_miss_rate_fortran'] - 0.05) < 1e-9
    assert abs(ps['llc_miss_rate_cpp'] - (8.0 / 120.0)) < 1e-9
    assert abs(ps['l1d_miss_rate_fortran'] - 0.05) < 1e-9
    assert abs(ps['frontend_stall_share_fortran'] - 0.1) < 1e-9
    assert len(summary['cases_table']) == 4

    meta = {
        'corpus': 'mystran', 'mode': 'release', 'tier': 'detailed',
        'fflags': '-O2 -falign-functions=64', 'cxxflags': '-O2 -falign-functions=64',
        'flags_hash': 'deadbeef', 'parity_problems': [], 'omp_threads': 1,
        'pairs': 1, 'warmup': 1, 'cpu_pin': '',
        'env': {'git_commit': '1111111', 'git_branch': 'master', 'git_dirty': False},
        'binaries': {'fort_binary_bytes': 100, 'cpp_binary_bytes': 200, 'binary_size_ratio': 2.0},
        'hotspots': {'fortran': [], 'cpp': [{'overhead_pct': 12.5, 'dso': 'a', 'symbol': 'foo'}]},
        'runs': {'fortran': fort, 'cpp': cpp},
    }
    with store_mod.Store(db) as s:
        s.perf_profiles.record('mystran', 'release', 'detailed', summary=summary, meta=meta)
        s.perf_profiles.record('arpackng', 'release', 'simple', summary=summary, meta={**meta, 'tier': 'simple'})
        det = s.perf_profiles.query(corpus='mystran', profile_tier='detailed')
        assert len(det) == 1
        assert det[0]['instructions_ratio'] == 1.2
        assert det[0]['l1d_miss_ratio'] == 1.5
        assert det[0]['dtlb_miss_ratio'] == 2.0
        assert det[0]['frontend_stall_ratio'] == 1.6
        assert det[0]['hotspots']['cpp'][0]['symbol'] == 'foo'

    rc = corpus_perf.main(['--history', '--corpus', 'mystran', '--db', str(db), '--limit', '5'])
    assert rc == 0
    out = capsys.readouterr().out
    assert 'mystran' in out and 'detailed' in out and '1.20' in out


def test_hygiene_warnings_cover_all_triggers() -> None:
    fort = [_rich_run(FORT, wall=2.0, user=1.0, sys_s=0.1, majflt=1)]
    cpp = [_rich_run(CPP, wall=2.0, user=1.9, sys_s=0.1, majflt=0)]
    env = {
        'scaling_governor': 'powersave',
        'cpu_count': 8,
        'loadavg_1m': 6.0,
        'swap_used_mb': 2048.0,
    }
    s = bench_metrics.compute_paired_perf_summary(fort, cpp, env_info=env, omp_threads=1)
    joined = ' | '.join(s['hygiene_warnings'])
    assert 'powersave' in joined
    assert 'load average' in joined
    assert 'swap' in joined
    assert 'major page faults' in joined
    assert 'CPU utilization' in joined


def test_parse_perf_report_strips_trailing_dash_columns() -> None:
    sample = (
        "    13.06%  libblas.so.3.12.1  [.] dgemv_        -      -\n"
        "     4.97%  python3.12         [.] sre_ucs1_match\n"
    )
    rows = corpus_perf._parse_perf_report_top(sample)
    assert rows == [
        {'overhead_pct': 13.06, 'dso': 'libblas.so.3.12.1', 'kind': '.', 'symbol': 'dgemv_'},
        {'overhead_pct': 4.97, 'dso': 'python3.12', 'kind': '.', 'symbol': 'sre_ucs1_match'},
    ]


def test_fold_perf_script_is_deterministic() -> None:
    sample = (
        "app 123 1.0: 1 cycles:u:\n"
        "\t400100 leaf+0x10 (/bin/app)\n"
        "\t400080 mid+0x4 (/bin/app)\n"
        "\t400010 main+0x1 (/bin/app)\n\n"
        "app 123 1.1: 1 cycles:u:\n"
        "\t400100 leaf+0x10 (/bin/app)\n"
        "\t400080 mid+0x4 (/bin/app)\n"
        "\t400010 main+0x1 (/bin/app)\n\n"
        "app 123 1.2: 1 cycles:u:\n"
        "\t400200 other+0x8 (/bin/app)\n"
        "\t400010 main+0x1 (/bin/app)\n"
    )
    expected = 'main;mid;leaf 2\nmain;other 1\n'
    assert corpus_perf._fold_perf_script(sample) == expected


def test_write_artifact_bundle_creates_all_files(tmp_path: Path) -> None:
    fort = [_rich_run(FORT, wall=10.0, user=9.0, sys_s=1.0)]
    cpp = [_rich_run(CPP, wall=12.0, user=11.0, sys_s=1.0)]
    summary = bench_metrics.compute_paired_perf_summary(fort, cpp)
    meta = {
        'corpus': 'demo', 'mode': 'release', 'tier': 'detailed',
        'fflags': '-O2 -falign-functions=64', 'cxxflags': '-O2 -falign-functions=64',
        'parity_problems': [], 'omp_threads': 1, 'pairs': 1, 'warmup': 0, 'cpu_pin': '',
    }
    report = corpus_perf.render_markdown(summary, meta)
    written = corpus_perf.write_artifact_bundle(
        tmp_path / 'bundle',
        summary,
        meta,
        report,
        profiles={
            'fortran': ('fort top\n', 'main;f 1\n'),
            'cpp': ('cpp top\n', 'main;c 2\n'),
        },
    )
    assert set(written) == {
        'summary.json',
        'report.md',
        'cases.tsv',
        'profile_fortran_top.txt',
        'profile_fortran.folded',
        'profile_cpp_top.txt',
        'profile_cpp.folded',
    }
    assert (tmp_path / 'bundle' / 'cases.tsv').read_text(encoding='utf-8').startswith('case\t')


def test_parse_conversion_output_extracts_hir_and_passes() -> None:
    sample = (
        'Parsed 165/165 file(s) successfully\n'
        '  [pass] ScopeCollectPass 0.42s rss=312MB peak=340MB\n'
        '  [pass] BoundLoweringPass 3.15s rss=620MB peak=700MB\n'
        '  [HIR] 6468 entities, 147014 nodes, 4559 storage plans\n'
        'Generated 165 file(s), 0 error(s), 330 output(s)\n'
    )
    parsed = corpus_perf._parse_conversion_output(sample)
    assert parsed['parsed_ok'] == 165 and parsed['parsed_total'] == 165
    assert parsed['files_ok'] == 165 and parsed['files_err'] == 0
    assert parsed['hir_entities'] == 6468
    assert parsed['hir_nodes'] == 147014
    assert parsed['hir_storage'] == 4559
    assert parsed['top_slow_passes'][0]['pass'] == 'BoundLoweringPass'
    assert parsed['top_mem_passes'][0]['peak_mb'] == 700.0


def test_subtree_pss_kb_reads_self() -> None:
    import os

    if Path('/proc/self/smaps_rollup').is_file():
        snap = corpus_perf._sample_subtree(os.getpid())
        assert snap['procs'] >= 1
        assert snap['tree_pss_kb'] > 0
        assert snap['tree_rss_kb'] >= snap['tree_pss_kb']
        assert os.getpid() in snap['pid_cpu']
        assert corpus_perf._subtree_pss_kb(os.getpid()) > 0


def test_perf_profiles_migrates_old_table_and_records_conversion(tmp_path: Path) -> None:
    import sqlite3

    db = tmp_path / 'legacy.db'
    conn = sqlite3.connect(str(db))
    conn.execute('CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
    conn.execute('INSERT INTO meta VALUES ("schema_version", ?)', (str(store_mod.SCHEMA_VERSION),))
    # Simulate an existing perf_profiles table created before convert_* columns existed.
    conn.execute(
        'CREATE TABLE perf_profiles ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, corpus TEXT NOT NULL, '
        'mode TEXT NOT NULL DEFAULT "", profile_tier TEXT NOT NULL, '
        'git_commit TEXT NOT NULL DEFAULT "", git_branch TEXT NOT NULL DEFAULT "", '
        'git_dirty INTEGER NOT NULL DEFAULT 0, valid INTEGER NOT NULL DEFAULT 0, '
        'invalid_reason TEXT NOT NULL DEFAULT "", parity_ok INTEGER NOT NULL DEFAULT 0, '
        'fflags TEXT NOT NULL DEFAULT "", cxxflags TEXT NOT NULL DEFAULT "", '
        'flags_hash TEXT NOT NULL DEFAULT "", omp_threads INTEGER, cpu_pin TEXT NOT NULL DEFAULT "", '
        'warmup INTEGER, pairs INTEGER, n_cases INTEGER, n_effective_cases INTEGER, '
        'n_short_cases INTEGER, fort_cpu_median_s REAL, cpp_cpu_median_s REAL, cpu_ratio REAL, '
        'fort_wall_median_s REAL, cpp_wall_median_s REAL, wall_ratio REAL, '
        'fort_user_median_s REAL, cpp_user_median_s REAL, fort_sys_median_s REAL, '
        'cpp_sys_median_s REAL, fort_cpu_util REAL, cpp_cpu_util REAL, '
        'non_overlapping INTEGER, within_noise INTEGER, geomean_ratio REAL, p50_ratio REAL, '
        'p90_ratio REAL, max_ratio REAL, fort_peak_rss_kb INTEGER, cpp_peak_rss_kb INTEGER, '
        'peak_rss_ratio REAL, fort_minflt INTEGER, cpp_minflt INTEGER, fort_majflt INTEGER, '
        'cpp_majflt INTEGER, fort_nvcsw INTEGER, cpp_nvcsw INTEGER, fort_nivcsw INTEGER, '
        'cpp_nivcsw INTEGER, fort_binary_bytes INTEGER, cpp_binary_bytes INTEGER, '
        'binary_size_ratio REAL, fort_binary_sha256 TEXT NOT NULL DEFAULT "", '
        'cpp_binary_sha256 TEXT NOT NULL DEFAULT "", fort_loc INTEGER, cpp_loc INTEGER, '
        'instructions_ratio REAL, cycles_ratio REAL, ipc_fortran REAL, ipc_cpp REAL, '
        'branch_miss_ratio REAL, cache_miss_ratio REAL, l1d_miss_ratio REAL, '
        'dtlb_miss_ratio REAL, frontend_stall_ratio REAL, artifact_dir TEXT NOT NULL DEFAULT "", '
        'env_json TEXT NOT NULL DEFAULT "{}", hygiene_warnings_json TEXT NOT NULL DEFAULT "[]", '
        'cases_json TEXT NOT NULL DEFAULT "[]", top_slow_json TEXT NOT NULL DEFAULT "[]", '
        'perf_stat_json TEXT NOT NULL DEFAULT "{}", hotspots_json TEXT NOT NULL DEFAULT "{}", '
        'runs_raw_json TEXT NOT NULL DEFAULT "{}")'
    )
    conn.commit()
    conn.close()

    conv = {
        'ok': True, 'cpu_count': 8, 'files_total': 10, 'files_ok': 10, 'files_err': 0,
        'wall_seconds': 5.0, 'user_seconds': 6.0, 'sys_seconds': 1.0, 'cpu_seconds': 7.0,
        'sys_pct': 1.0 / 7.0, 'cpu_util': 1.4, 'effective_cores': 1.4,
        'parallel_efficiency': 0.175, 'peak_procs': 6, 'avg_procs': 2.5,
        'peak_rss_kb': 204800, 'peak_tree_pss_kb': 307200, 'avg_tree_pss_kb': 153600,
        'peak_tree_rss_kb': 409600, 'pss_per_kloc_kb': 307200.0,
        'rusage': {'minflt': 1000, 'majflt': 0, 'nvcsw': 40, 'nivcsw': 5},
        'fort_loc': 1000, 'cpp_loc': 2500, 'loc_expansion_ratio': 2.5,
        'loc_per_sec': 200.0, 'files_per_sec': 2.0,
        'hir_entities': 100, 'hir_nodes': 1000, 'hir_storage': 50,
        'steps': {'parse': 1.5, 'transpile': 3.5},
        'step_stats': {
            'parse': {'wall_s': 1.5, 'cpu_s': 6.0, 'effective_cores': 4.0,
                      'parallel_efficiency': 0.5, 'peak_procs': 6,
                      'peak_tree_pss_kb': 307200, 'peak_tree_rss_kb': 409600},
            'transpile': {'wall_s': 3.5, 'cpu_s': 3.4, 'effective_cores': 0.97,
                          'parallel_efficiency': 0.121, 'peak_procs': 1,
                          'peak_tree_pss_kb': 204800, 'peak_tree_rss_kb': 220000},
        },
        'passes': [{'pass': 'EmitPass', 'seconds': 1.2, 'rss_mb': 180.0, 'peak_mb': 200.0}],
        'top_slow_passes': [{'pass': 'EmitPass', 'seconds': 1.2, 'rss_mb': 180.0, 'peak_mb': 200.0}],
        'timeline': [{'t_s': 0.2, 'step': 'parse', 'procs': 6,
                      'tree_pss_kb': 307200, 'tree_rss_kb': 409600}],
    }
    fort = [_rich_run(FORT, wall=10.0, user=9.0, sys_s=1.0)]
    cpp = [_rich_run(CPP, wall=12.0, user=11.0, sys_s=1.0)]
    summary = bench_metrics.compute_paired_perf_summary(fort, cpp)
    meta = {
        'corpus': 'demo', 'mode': 'release', 'tier': 'detailed',
        'fflags': '-O2 -falign-functions=64', 'cxxflags': '-O2 -falign-functions=64',
        'parity_problems': [], 'omp_threads': 1, 'pairs': 1, 'warmup': 0, 'cpu_pin': '',
        'convert': conv, 'env': {'git_commit': 'abcdef0'},
    }
    with store_mod.Store(db) as s:
        rid = s.perf_profiles.record('demo', 'release', 'detailed', summary=summary, meta=meta)
        assert rid == 1
        row = s.perf_profiles.latest('demo')
        assert row is not None
        assert row['convert_ok'] == 1
        assert row['convert_wall_s'] == 5.0
        assert row['convert_effective_cores'] == 1.4
        assert row['convert_parallel_efficiency'] == 0.175
        assert row['convert_peak_procs'] == 6
        assert row['convert_peak_tree_pss_kb'] == 307200
        assert row['convert_avg_tree_pss_kb'] == 153600
        assert row['convert_peak_tree_rss_kb'] == 409600
        assert row['convert_minflt'] == 1000
        assert row['loc_expansion_ratio'] == 2.5
        assert row['convert_hir_entities'] == 100
        assert row['convert']['steps']['parse'] == 1.5
        assert 'timeline' not in row['convert']  # kept out of SQLite, saved to TSV
        assert s.check() == []

    report = corpus_perf.render_markdown(summary, meta)
    assert '## E. Conversion efficiency' in report
    assert 'effective cores' in report
    assert 'EmitPass' in report
    hist = corpus_perf.render_history([row])
    assert 'conv_s' in hist and 'c_cor' in hist and '5.0' in hist and '1.40' in hist and '300' in hist
    written = corpus_perf.write_artifact_bundle(tmp_path / 'b', summary, meta, report)
    assert 'convert_passes.tsv' in written
    assert 'convert_timeline.tsv' in written


def test_parse_conversion_output_sums_multi_batch_counts_and_aggregates_passes() -> None:
    sample = (
        'Parsed 100/102 file(s) successfully\n'
        '  [pass] ScopeCollectPass 0.40s rss=300MB peak=320MB\n'
        '  [pass] BoundLoweringPass 1.50s rss=600MB peak=700MB\n'
        '  [HIR] 1000 entities, 20000 nodes, 500 storage plans\n'
        'Generated 100 file(s), 2 error(s), 200 output(s)\n'
        'Parsed 50/50 file(s) successfully\n'
        '  [pass] ScopeCollectPass 0.25s rss=280MB peak=350MB\n'
        '  [pass] BoundLoweringPass 2.25s rss=650MB peak=900MB\n'
        '  [HIR] 500 entities, 12000 nodes, 300 storage plans\n'
        'Generated 50 file(s), 0 error(s), 100 output(s)\n'
        'Parsed 15/16 file(s) successfully\n'
        '  [pass] ScopeCollectPass 0.15s rss=210MB peak=250MB\n'
        '  [pass] BoundLoweringPass 0.75s rss=400MB peak=550MB\n'
        '  [HIR] 200 entities, 4000 nodes, 100 storage plans\n'
        'Generated 15 file(s), 1 error(s), 30 output(s)\n'
    )
    parsed = corpus_perf._parse_conversion_output(sample)
    assert parsed['parsed_ok'] == 165
    assert parsed['parsed_total'] == 168
    assert parsed['files_ok'] == 165
    assert parsed['files_err'] == 3
    assert parsed['hir_entities'] == 1700
    assert parsed['hir_nodes'] == 36000
    assert parsed['hir_storage'] == 900
    assert len(parsed['passes']) == 6

    top_slow = parsed['top_slow_passes']
    assert top_slow[0]['pass'] == 'BoundLoweringPass'
    assert top_slow[0]['seconds'] == 4.5
    assert top_slow[0]['rss_mb'] == 650.0
    assert top_slow[0]['peak_mb'] == 900.0
    assert top_slow[0]['calls'] == 3
    assert top_slow[1]['pass'] == 'ScopeCollectPass'
    assert top_slow[1]['seconds'] == 0.8
    assert top_slow[1]['peak_mb'] == 350.0
    assert top_slow[1]['calls'] == 3

    top_mem = parsed['top_mem_passes']
    assert top_mem[0]['pass'] == 'BoundLoweringPass'
    assert top_mem[0]['peak_mb'] == 900.0
    assert top_mem[0]['calls'] == 3


def test_render_markdown_handles_none_effective_cores_for_short_step() -> None:
    fort = [_rich_run(FORT, wall=10.0, user=9.0, sys_s=1.0)]
    cpp = [_rich_run(CPP, wall=12.0, user=11.0, sys_s=1.0)]
    summary = bench_metrics.compute_paired_perf_summary(fort, cpp)
    meta = {
        'corpus': 'demo', 'mode': 'release', 'tier': 'simple',
        'fflags': '-O2 -falign-functions=64', 'cxxflags': '-O2 -falign-functions=64',
        'parity_problems': [], 'omp_threads': 1, 'pairs': 1, 'warmup': 0, 'cpu_pin': '',
        'convert': {
            'ok': True, 'cpu_count': 8, 'files_total': 10, 'files_ok': 10, 'files_err': 0,
            'wall_seconds': 5.0, 'user_seconds': 5.0, 'sys_seconds': 0.5, 'cpu_seconds': 5.5,
            'sys_pct': 0.09, 'effective_cores': 1.1, 'parallel_efficiency': 0.1375,
            'peak_procs': 2, 'avg_procs': 1.0, 'peak_rss_kb': 102400,
            'peak_tree_pss_kb': 102400, 'avg_tree_pss_kb': 80000, 'peak_tree_rss_kb': 110000,
            'pss_per_kloc_kb': 10240.0, 'fort_loc': 1000, 'cpp_loc': 2000,
            'loc_expansion_ratio': 2.0, 'loc_per_sec': 200.0, 'files_per_sec': 2.0,
            'step_stats': {
                'fallback': {
                    'wall_s': 0.002, 'cpu_s': 1.73, 'effective_cores': None,
                    'parallel_efficiency': None, 'peak_procs': 11,
                    'peak_tree_pss_kb': 3072000, 'peak_tree_rss_kb': 3100000,
                },
            },
        },
    }
    report = corpus_perf.render_markdown(summary, meta)
    assert 'fallback' in report
    assert '1730' not in report
    assert '|     - |' in report


