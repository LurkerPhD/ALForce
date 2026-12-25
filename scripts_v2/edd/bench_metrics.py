"""Parse and persist corpus benchmark & performance runs into SQLite ``bench_runs``.

Every workflow-triggered corpus benchmark (origin reference, all-C++ baseline,
all-C++ sweep, per-stem mixed run, or bisect batch) calls :func:`record_bench_run`
so pass counts, total CPU/wall time, per-case timings, and C++/Fortran ratios
are durably recorded in ``.alforce/state.db``.
"""

from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path
from typing import Any

from . import store as store_mod

_SUMMARY_RE = re.compile(
    r'PASS:\s*(\d+)\s*,\s*FAIL:\s*(\d+)\s*,\s*TOTAL:\s*(\d+)'
)
_CPU_RE = re.compile(r'Benchmark Total CPU time:\s*([0-9]+(?:\.[0-9]+)?)s')
_CASE_LINE_RE = re.compile(
    r'^(PASS|FAIL|CRASHED|DIFF|TIMEOUT)\s+(\S+)\s+\(([0-9]+(?:\.[0-9]+)?)s\)'
)


def parse_ctest_cost_data(build_dir: Path | None) -> dict[str, float]:
    """Read per-test timings from CTest's ``CTestCostData.txt`` when present."""
    if build_dir is None:
        return {}
    candidates = [
        build_dir / 'build' / 'Testing' / 'Temporary' / 'CTestCostData.txt',
        build_dir / 'Testing' / 'Temporary' / 'CTestCostData.txt',
    ]
    for path in candidates:
        if not path.is_file():
            continue
        cases: dict[str, float] = {}
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        for line in text.splitlines():
            parts = line.split()
            if len(parts) < 3 or line.startswith('---'):
                continue
            try:
                sec = float(parts[2])
            except ValueError:
                continue
            cases[parts[0]] = round(sec, 4)
        if cases:
            return cases
    return {}


def parse_bench_metrics(
    bench_out: str,
    build_dir: Path | None = None,
    *,
    wall_seconds: float | None = None,
) -> dict[str, Any]:
    """Extract pass/fail counts, CPU time, and per-case timings from a run."""
    passed = 0
    failed = 0
    total = 0
    cpu_seconds: float | None = None
    line_cases: dict[str, float] = {}

    for line in (bench_out or '').splitlines():
        s = line.strip()
        m_sum = _SUMMARY_RE.search(s)
        if m_sum:
            passed = int(m_sum.group(1))
            failed = int(m_sum.group(2))
            total = int(m_sum.group(3))
            continue
        m_cpu = _CPU_RE.search(s)
        if m_cpu:
            cpu_seconds = float(m_cpu.group(1))
            continue
        m_case = _CASE_LINE_RE.match(s)
        if m_case:
            line_cases[m_case.group(2)] = round(float(m_case.group(3)), 4)

    # CTestCostData.txt carries exact per-test timings (e.g. NJOY2016's 87
    # tests) whereas suite-level PASS lines often report shared suite wall time.
    # Only adopt CTest timings when they match the run's reported case set 1-to-1;
    # never let a stale or partial CTestCostData.txt mask missing results.
    ctest_cases = parse_ctest_cost_data(build_dir)
    if ctest_cases and line_cases:
        if len(ctest_cases) == len(line_cases) and set(ctest_cases) == set(line_cases):
            cases = ctest_cases
        else:
            cases = line_cases
    elif ctest_cases:
        cases = ctest_cases
    else:
        cases = line_cases
    case_sum_seconds = round(sum(cases.values()), 4) if cases else None
    if total == 0 and ctest_cases and not line_cases:
        total = len(ctest_cases)
    count_mismatch = bool(
        (total > 0 and line_cases and len(line_cases) != total)
        or (total > 0 and ctest_cases and len(ctest_cases) != total)
    )

    return {
        'passed': passed,
        'failed': failed,
        'total': total,
        'cpu_seconds': (round(cpu_seconds, 4) if cpu_seconds is not None else None),
        'wall_seconds': (round(wall_seconds, 4) if wall_seconds is not None else None),
        'case_sum_seconds': case_sum_seconds,
        'cases': cases,
        'ctest_cases_count': len(ctest_cases),
        'count_mismatch': count_mismatch,
    }


def _short_git_head(repo_root: Path | None) -> str:
    if repo_root is None:
        return ''
    try:
        r = subprocess.run(
            ['git', 'rev-parse', '--short', 'HEAD'],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return r.stdout.strip() if r.returncode == 0 else ''
    except OSError:
        return ''


def record_bench_run(
    db_path: Path | str,
    *,
    corpus: str,
    stage: str,
    side: str,
    ok: bool,
    bench_out: str = '',
    build_dir: Path | None = None,
    wall_seconds: float | None = None,
    repo_root: Path | None = None,
    git_commit: str = '',
    workflow_id: str = '',
    run_id: str = '',
    unit_key: str = '',
    n_cpp_stems: int = 0,
    n_total_stems: int = 0,
) -> int | None:
    """Parse metrics from *bench_out* / *build_dir* and append to ``bench_runs``."""
    metrics = parse_bench_metrics(bench_out, build_dir, wall_seconds=wall_seconds)
    if metrics['total'] == 0 and ok and metrics['cases']:
        metrics['passed'] = len(metrics['cases'])
        metrics['total'] = len(metrics['cases'])
    commit = git_commit or _short_git_head(repo_root)
    try:
        with store_mod.Store(db_path) as s:
            return s.bench_runs.record(
                corpus,
                stage,
                side,
                ok=ok,
                git_commit=commit,
                workflow_id=workflow_id,
                run_id=run_id,
                unit_key=unit_key,
                n_cpp_stems=n_cpp_stems,
                n_total_stems=n_total_stems,
                passed=metrics['passed'],
                failed=metrics['failed'],
                total=metrics['total'],
                cpu_seconds=metrics['cpu_seconds'],
                wall_seconds=metrics['wall_seconds'],
                case_sum_seconds=metrics['case_sum_seconds'],
                cases=metrics['cases'],
            )
    except Exception:
        return None


# ── Paired Fortran/C++ performance summary ──────────────────────────────────
#
# One number cannot describe a corpus: a total-time ratio hides a single case
# that is 30x slower behind fifty that are equal, and says nothing about memory.
# ``compute_paired_perf_summary`` reduces several alternating runs per side to
# four views — total, per-case distribution, memory, hardware counters — and
# refuses (``valid=False``) to produce a ratio from runs that are not the same
# measurement on both sides.

_PERF_NOISE_BAND = 0.02  # below ~2% a single session cannot tell two builds apart


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    return ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) / 2.0


def _quantile(values: list[float], q: float) -> float:
    """Linear-interpolated quantile of *values* (``q`` in [0, 1])."""
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = q * (len(ordered) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def _spread(values: list[float]) -> dict[str, float]:
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / len(values)
    return {
        'min': min(values),
        'median': _median(values),
        'max': max(values),
        'rsd': (var ** 0.5 / mean) if mean > 0.0 else 0.0,
    }


def _run_seconds(run: dict[str, Any]) -> float | None:
    for key in ('cpu_seconds', 'case_sum_seconds'):
        val = run.get(key)
        if val is not None and float(val) > 0.0:
            return float(val)
    return None


def _invalid(reason: str) -> dict[str, Any]:
    return {'valid': False, 'invalid_reason': reason}


def compute_paired_perf_summary(
    fort_runs: list[dict[str, Any]],
    cpp_runs: list[dict[str, Any]],
    *,
    min_case_seconds: float = 0.05,
    perf_fort: list[dict[str, float]] | None = None,
    perf_cpp: list[dict[str, float]] | None = None,
    env_info: dict[str, Any] | None = None,
    omp_threads: int = 1,
) -> dict[str, Any]:
    """Summarize alternating Fortran / C++ suite runs of the same corpus.

    Each run is a dict with ``ok``, ``failed``, ``cpu_seconds`` (or
    ``case_sum_seconds``), ``cases`` (``{name: seconds}``) and optionally
    ``wall_seconds``, ``user_seconds``, ``sys_seconds``, ``peak_rss_kb`` and
    ``rusage`` (``minflt``, ``majflt``, ``nvcsw``, ``nivcsw``, ``inblock``,
    ``oublock``).  Hardware counters come from *perf_fort* / *perf_cpp* (the
    separate counter pass of the detailed profile) or, for older callers,
    from a per-run ``perf`` dict.

    The summary is invalid — and carries no ratio — unless every run passed
    and every run, on both sides, executed exactly the same cases.
    """
    if not fort_runs or not cpp_runs:
        return _invalid('need at least one run per side')
    for side, runs in (('fortran', fort_runs), ('cpp', cpp_runs)):
        for run in runs:
            if not run.get('ok') or int(run.get('failed') or 0) > 0:
                return _invalid(f'{side} run did not pass completely')
            if _run_seconds(run) is None:
                return _invalid(f'{side} run reported no CPU time')
    case_sets = {frozenset((run.get('cases') or {}).keys()) for run in (*fort_runs, *cpp_runs)}
    if len(case_sets) != 1:
        return _invalid('runs executed different case sets')
    case_names = sorted(next(iter(case_sets)))

    fort_secs = [float(_run_seconds(r) or 0.0) for r in fort_runs]
    cpp_secs = [float(_run_seconds(r) or 0.0) for r in cpp_runs]
    fort_med, cpp_med = _median(fort_secs), _median(cpp_secs)
    ratio = cpp_med / fort_med
    non_overlapping = max(fort_secs) < min(cpp_secs) or max(cpp_secs) < min(fort_secs)

    effective: list[tuple[str, float, float, float]] = []
    cases_table: list[dict[str, Any]] = []
    n_short = 0
    for name in case_names:
        f_t = _median([float(r['cases'][name]) for r in fort_runs])
        c_t = _median([float(r['cases'][name]) for r in cpp_runs])
        is_effective = f_t >= min_case_seconds and c_t > 0.0
        cases_table.append({
            'case': name, 'fortran_s': f_t, 'cpp_s': c_t,
            'ratio': (c_t / f_t) if f_t > 0.0 else None, 'effective': is_effective,
        })
        if not is_effective:
            n_short += 1
            continue
        effective.append((name, f_t, c_t, c_t / f_t))
    case_ratios = [row[3] for row in effective]

    summary: dict[str, Any] = {
        'valid': True,
        'invalid_reason': '',
        'n_runs_fortran': len(fort_runs),
        'n_runs_cpp': len(cpp_runs),
        'n_cases': len(case_names),
        'weighted_cpu_ratio': ratio,
        'fortran_cpu': _spread(fort_secs),
        'cpp_cpu': _spread(cpp_secs),
        'non_overlapping': non_overlapping,
        'within_noise': abs(ratio - 1.0) < _PERF_NOISE_BAND or not non_overlapping,
        'min_case_seconds': min_case_seconds,
        'n_effective_cases': len(effective),
        'n_short_cases': n_short,
        'cases_table': cases_table,
    }
    if case_ratios:
        summary.update({
            'geomean_ratio': math.exp(sum(math.log(r) for r in case_ratios) / len(case_ratios)),
            'p50_ratio': _quantile(case_ratios, 0.50),
            'p90_ratio': _quantile(case_ratios, 0.90),
            'max_ratio': max(case_ratios),
            'top_slow_cases': [
                {'case': n, 'fortran_s': f, 'cpp_s': c, 'ratio': r}
                for n, f, c, r in sorted(effective, key=lambda row: -row[3])[:3]
            ],
        })
    else:
        summary.update({
            'geomean_ratio': None, 'p50_ratio': None, 'p90_ratio': None,
            'max_ratio': None, 'top_slow_cases': [],
        })

    f_res = _resources(fort_runs)
    c_res = _resources(cpp_runs)
    summary['resources'] = {
        'fortran': f_res,
        'cpp': c_res,
        'wall_ratio': (
            c_res['wall_median'] / f_res['wall_median']
            if f_res.get('wall_median') and c_res.get('wall_median') else None
        ),
    }
    summary['peak_rss_kb_fortran'] = f_res['peak_rss_kb']
    summary['peak_rss_kb_cpp'] = c_res['peak_rss_kb']
    summary['peak_rss_ratio'] = (
        c_res['peak_rss_kb'] / f_res['peak_rss_kb']
        if f_res['peak_rss_kb'] and c_res['peak_rss_kb'] else None
    )

    f_perf = perf_fort if perf_fort is not None else [r['perf'] for r in fort_runs if r.get('perf')]
    c_perf = perf_cpp if perf_cpp is not None else [r['perf'] for r in cpp_runs if r.get('perf')]
    summary['perf_stat'] = perf_ratios(f_perf, c_perf)
    summary['hygiene_warnings'] = _hygiene_warnings(
        f_res, c_res, env_info or {}, omp_threads)
    return summary


_RUSAGE_COUNTERS = ('minflt', 'majflt', 'nvcsw', 'nivcsw', 'inblock', 'oublock')


def _resources(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Reduce the OS-level resource usage of one side's runs."""
    def med(key: str) -> float | None:
        vals = [float(r[key]) for r in runs if r.get(key) is not None]
        return _median(vals) if vals else None

    user, sys_ = med('user_seconds'), med('sys_seconds')
    wall = med('wall_seconds')
    cpu = (user or 0.0) + (sys_ or 0.0)
    rss = [int(r['peak_rss_kb']) for r in runs if r.get('peak_rss_kb')]
    out: dict[str, Any] = {
        'wall_median': wall,
        'user_median': user,
        'sys_median': sys_,
        'cpu_util': (cpu / wall) if (wall and user is not None and sys_ is not None) else None,
        'sys_pct': (sys_ / cpu) if (cpu > 0.0 and sys_ is not None) else None,
        'peak_rss_kb': max(rss) if rss else None,
    }
    for key in _RUSAGE_COUNTERS:
        vals = [float((r.get('rusage') or {})[key]) for r in runs
                if (r.get('rusage') or {}).get(key) is not None]
        out[key] = _median(vals) if vals else None
        out[f'{key}_max'] = max(vals) if vals else None
    return out


def _hygiene_warnings(
    f_res: dict[str, Any], c_res: dict[str, Any], env: dict[str, Any], omp_threads: int,
) -> list[str]:
    """Reasons to distrust the timing, stated as facts about the session."""
    warnings: list[str] = []
    governor = env.get('scaling_governor')
    if governor and governor != 'performance':
        warnings.append(f'cpu frequency governor is {governor!r}, not performance')
    cpus = int(env.get('cpu_count') or 1)
    load = env.get('loadavg_1m')
    if load is not None and float(load) > 0.5 * cpus:
        warnings.append(f'1-minute load average {float(load):.1f} exceeds half of {cpus} cpus')
    if float(env.get('swap_used_mb') or 0.0) > 1024.0:
        warnings.append(f"{float(env['swap_used_mb']):.0f} MB of swap in use")
    for side, res in (('Fortran', f_res), ('C++', c_res)):
        if (res.get('majflt_max') or 0.0) > 0.0:
            warnings.append(f'{side} run took major page faults (swap or cold file cache)')
        util, wall = res.get('cpu_util'), res.get('wall_median')
        if omp_threads == 1 and util is not None and wall and wall >= 1.0 and util < 0.85:
            warnings.append(
                f'{side} CPU utilization {util:.0%} with one thread: waiting on I/O, '
                'locks or other processes')
    return warnings


def perf_ratios(
    fort_perf: list[dict[str, float]], cpp_perf: list[dict[str, float]],
) -> dict[str, Any] | None:
    """Ratios, rates and raw medians of the hardware counters (None if absent)."""
    def med(runs: list[dict[str, float]], key: str) -> float | None:
        vals = [float(r[key]) for r in runs if r.get(key)]
        return _median(vals) if vals else None

    keys = (
        'instructions', 'cycles', 'branches', 'branch_misses', 'cache_references',
        'cache_misses', 'l1d_loads', 'l1d_load_misses', 'dtlb_load_misses',
        'stalled_cycles_frontend', 'task_clock_ms', 'context_switches',
        'cpu_migrations', 'page_faults',
    )
    f = {k: med(fort_perf, k) for k in keys}
    c = {k: med(cpp_perf, k) for k in keys}
    if not (f['instructions'] and c['instructions'] and f['cycles'] and c['cycles']):
        return None

    def ratio(key: str) -> float | None:
        return (c[key] / f[key]) if (f[key] and c[key]) else None

    def rate(side: dict[str, float | None], num: str, den: str) -> float | None:
        return (side[num] / side[den]) if (side[num] is not None and side[den]) else None

    out: dict[str, Any] = {
        'instructions_ratio': ratio('instructions'),
        'cycles_ratio': ratio('cycles'),
        'ipc_fortran': f['instructions'] / f['cycles'],
        'ipc_cpp': c['instructions'] / c['cycles'],
        'branch_miss_ratio': ratio('branch_misses'),
        'cache_miss_ratio': ratio('cache_misses'),
        'l1d_miss_ratio': ratio('l1d_load_misses'),
        'dtlb_miss_ratio': ratio('dtlb_load_misses'),
        'frontend_stall_ratio': ratio('stalled_cycles_frontend'),
        'branch_miss_rate_fortran': rate(f, 'branch_misses', 'branches'),
        'branch_miss_rate_cpp': rate(c, 'branch_misses', 'branches'),
        'llc_miss_rate_fortran': rate(f, 'cache_misses', 'cache_references'),
        'llc_miss_rate_cpp': rate(c, 'cache_misses', 'cache_references'),
        'l1d_miss_rate_fortran': rate(f, 'l1d_load_misses', 'l1d_loads'),
        'l1d_miss_rate_cpp': rate(c, 'l1d_load_misses', 'l1d_loads'),
        'frontend_stall_share_fortran': rate(f, 'stalled_cycles_frontend', 'cycles'),
        'frontend_stall_share_cpp': rate(c, 'stalled_cycles_frontend', 'cycles'),
        'fortran': f,
        'cpp': c,
    }
    return out
