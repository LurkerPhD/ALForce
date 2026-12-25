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
