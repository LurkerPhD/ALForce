"""Parse and persist corpus benchmark & performance runs into SQLite ``bench_runs``.

Every workflow-triggered corpus benchmark (origin reference, all-C++ baseline,
all-C++ sweep, per-stem mixed run, or bisect batch) calls :func:`record_bench_run`
so pass counts, total CPU/wall time, per-case timings, and C++/Fortran ratios
are durably recorded in ``.alforce/state.db``.
"""

from __future__ import annotations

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
