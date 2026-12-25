#!/usr/bin/env python3
"""scripts_v2/corpus_perf.py — paired Fortran / C++ performance of one corpus.

A single total-time ratio is not a performance measurement: it hides one case
that is 30x slower behind fifty that are equal, it says nothing about memory,
and when the Fortran side was merely reused from an old session it is not even
a ratio of the same thing.  This tool takes the corpus's own suite, runs it
against BOTH builds in the same session in alternating order, and reports
four views (see docs/performance.md §8):

  A. time      total CPU ratio, per-case geomean / P50 / P90 / max, slowest cases
  B. counters  instructions, cycles, IPC, branch / cache misses  (--perf-stat)
  C. memory    peak resident set of the heaviest process, per side
  D. build     the flags both sides were built with, and whether they match

It never builds and never converts: it measures what ``origin_<mode>`` and
``curr`` already are.  It refuses to print a ratio (``valid: false``) when a
run failed, or when the runs did not execute the same cases.

Usage:
  python3 scripts_v2/corpus_perf.py -c configs/f2c_mystran.json
  python3 scripts_v2/corpus_perf.py -c configs/f2c_lapack.json --pairs 5 \\
      --cpu-pin 2-5 --perf-stat --json-out /tmp/lapack_perf.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import resource
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scripts_v2  # noqa: E402,F401  (bootstraps the ALCorpora submodule path)

RESULT_PREFIX = 'F2C_PERF_RESULT '
_OPT_RE = re.compile(r'(?<![\w-])-O(?:[0-3sgz]|fast)\b')
_ALIGN_FLAG = '-falign-functions=64'
_PERF_EVENTS = {
    'instructions': 'instructions',
    'cycles': 'cycles',
    'branch-misses': 'branch_misses',
    'cache-misses': 'cache_misses',
}


def _opt_level(flags: str) -> str | None:
    """The LAST ``-O`` option wins in GCC/ifort, so read the last one."""
    found = _OPT_RE.findall(flags or '')
    return found[-1] if found else None


def check_build_parity(fflags: str, cxxflags: str) -> list[str]:
    """Return the reasons the two builds are not comparable (empty = comparable)."""
    problems: list[str] = []
    f_opt, c_opt = _opt_level(fflags), _opt_level(cxxflags)
    if f_opt != c_opt:
        problems.append(f'optimization level differs: Fortran {f_opt}, C++ {c_opt}')
    for side, flags in (('Fortran', fflags), ('C++', cxxflags)):
        if _ALIGN_FLAG not in (flags or ''):
            problems.append(f'{side} flags lack {_ALIGN_FLAG}')
    return problems


def effective_flags(ctx: Any) -> tuple[str, str]:
    """The flags both builds were really compiled with.

    A corpus's mode flags are only part of it: its ``policy_flags`` (the fixed
    ``-falign-functions=64`` of §3) are applied to the C++ build and to the
    pure-Fortran reference alike by the builder, so they belong to both sides.
    """
    policy = ' '.join(str(f) for f in (getattr(ctx.builder.layout, 'policy_flags', ()) or ()))
    return (f'{ctx.fflags} {policy}'.strip(), f'{ctx.cxxflags} {policy}'.strip())


def _load_context(config_path: str, mode: str) -> Any:
    from edd.store import resolve_corpus
    from orch.ctx_shim import CtxShim, WorkflowConfig

    repo_root = Path(__file__).resolve().parent.parent
    wf_cfg = WorkflowConfig(
        config_path=str(Path(config_path).resolve()),
        repo_root=str(repo_root),
        db_path=str(repo_root / '.alforce' / 'state.db'),
        corpus=resolve_corpus('', str(Path(config_path).resolve())),
        mode=mode,
        extra_args={'all_cpp': True},
    )
    return CtxShim.from_config(wf_cfg, resolve_plan=True, load_deps=False)


def run_one(config_path: str, mode: str, side: str, timeout: int) -> dict[str, Any]:
    """Run the corpus suite once against one build, in THIS process tree.

    Executed in a fresh interpreter per measurement so that
    ``RUSAGE_CHILDREN.ru_maxrss`` is the peak of the heaviest process this
    one run started — not a high-water mark inherited from an earlier run.
    """
    from alcorpora.verify import reference as bench
    from edd import bench_metrics

    ctx = _load_context(config_path, mode)
    build_dir = Path(ctx.origin_dir if side == 'fortran' else ctx.build_curr)
    t0 = time.monotonic()
    out, ok = bench.run_benchmark_suite(
        None, timeout=timeout, cfg=ctx.cfg,
        origin_dir=ctx.origin_dir, build_dir=build_dir,
    )
    wall = time.monotonic() - t0
    metrics = bench_metrics.parse_bench_metrics(out, build_dir, wall_seconds=wall)
    metrics['ok'] = bool(ok)
    metrics['peak_rss_kb'] = int(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
    return metrics


def _parse_perf_stat(stderr: str) -> dict[str, float] | None:
    """Read ``perf stat -x,`` CSV lines: ``value,unit,event,...``."""
    counters: dict[str, float] = {}
    for line in stderr.splitlines():
        parts = line.split(',')
        if len(parts) < 3:
            continue
        event = parts[2].split(':')[0]
        key = _PERF_EVENTS.get(event)
        if key is None:
            continue
        try:
            counters[key] = float(parts[0])
        except ValueError:
            continue
    return counters or None


def _measure(args: argparse.Namespace, side: str, env: dict[str, str]) -> dict[str, Any]:
    """Spawn one isolated measurement and return its result dict."""
    inner = [
        sys.executable, str(Path(__file__).resolve()),
        '-c', args.config, '--mode', args.mode,
        '--timeout', str(args.timeout), '--_run-one', side,
    ]
    cmd: list[str] = []
    if args.cpu_pin:
        cmd += ['taskset', '-c', args.cpu_pin]
    use_perf = bool(args.perf_stat and shutil.which('perf'))
    if use_perf:
        cmd += ['perf', 'stat', '-x,', '-e', ','.join(_PERF_EVENTS), '--']
    cmd += inner
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, errors='replace')
    for line in proc.stdout.splitlines():
        if line.startswith(RESULT_PREFIX):
            result = json.loads(line[len(RESULT_PREFIX):])
            result['perf'] = _parse_perf_stat(proc.stderr) if use_perf else None
            return result
    return {
        'ok': False, 'failed': 1, 'cases': {},
        'error': (proc.stderr or proc.stdout)[-400:],
    }


def render_markdown(summary: dict[str, Any], meta: dict[str, Any]) -> str:
    """Render the four views as a short report."""
    lines = [f"# Corpus performance — {meta['corpus']} ({meta['mode']})", '']
    lines.append(f"build parity: {'OK' if not meta['parity_problems'] else 'MISMATCH'}")
    for problem in meta['parity_problems']:
        lines.append(f'  - {problem}')
    lines.append(
        f"flags  Fortran: `{meta['fflags']}`  C++: `{meta['cxxflags']}`")
    lines.append(
        f"env    OMP_NUM_THREADS={meta['omp_threads']}  pairs={meta['pairs']}  "
        f"warmup={meta['warmup']}  cpu-pin={meta['cpu_pin'] or '-'}")
    lines.append('')
    if not summary.get('valid'):
        lines.append(f"**INVALID — no ratio reported**: {summary.get('invalid_reason')}")
        return '\n'.join(lines)

    def fmt(x: float | None, spec: str = '.3f') -> str:
        return '-' if x is None else format(x, spec)

    f_cpu, c_cpu = summary['fortran_cpu'], summary['cpp_cpu']
    lines += [
        '## A. Time (C++ / Fortran)',
        f"- total CPU ratio: **{fmt(summary['weighted_cpu_ratio'])}x**  "
        f"(Fortran {fmt(f_cpu['median'], '.2f')}s [{fmt(f_cpu['min'], '.2f')}-{fmt(f_cpu['max'], '.2f')}], "
        f"C++ {fmt(c_cpu['median'], '.2f')}s [{fmt(c_cpu['min'], '.2f')}-{fmt(c_cpu['max'], '.2f')}], "
        f"RSD {fmt(100 * f_cpu['rsd'], '.1f')}% / {fmt(100 * c_cpu['rsd'], '.1f')}%)",
        f"- ranges {'do not overlap' if summary['non_overlapping'] else 'overlap'}"
        f"{' — difference is within noise' if summary['within_noise'] else ''}",
        f"- per case (n={summary['n_effective_cases']} cases >= "
        f"{summary['min_case_seconds'] * 1000:.0f} ms in Fortran; "
        f"{summary['n_short_cases']} shorter ones excluded): "
        f"geomean {fmt(summary['geomean_ratio'])}x, P50 {fmt(summary['p50_ratio'])}x, "
        f"P90 {fmt(summary['p90_ratio'])}x, max {fmt(summary['max_ratio'])}x",
    ]
    for row in summary['top_slow_cases']:
        lines.append(
            f"  - {row['case']}: {row['cpp_s']:.3f}s vs {row['fortran_s']:.3f}s = {row['ratio']:.2f}x")
    perf = summary.get('perf_stat')
    lines += ['', '## B. Hardware counters']
    if perf:
        lines.append(
            f"- instructions {fmt(perf['instructions_ratio'])}x, cycles {fmt(perf['cycles_ratio'])}x, "
            f"IPC {fmt(perf['ipc_fortran'], '.2f')} -> {fmt(perf['ipc_cpp'], '.2f')}")
        if 'branch_miss_ratio' in perf or 'cache_miss_ratio' in perf:
            lines.append(
                f"- branch-misses {fmt(perf.get('branch_miss_ratio'))}x, "
                f"cache-misses {fmt(perf.get('cache_miss_ratio'))}x")
    else:
        lines.append('- not measured (pass --perf-stat; needs `perf` and counter access)')
    rss_f, rss_c = summary['peak_rss_kb_fortran'], summary['peak_rss_kb_cpp']
    lines += [
        '', '## C. Memory (heaviest single process)',
        f"- peak RSS Fortran {fmt(rss_f and rss_f / 1024, '.1f')} MiB, "
        f"C++ {fmt(rss_c and rss_c / 1024, '.1f')} MiB, ratio {fmt(summary['peak_rss_ratio'], '.2f')}x",
    ]
    return '\n'.join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('-c', '--config', required=True, help='corpus config (configs/f2c_*.json)')
    ap.add_argument('-m', '--mode', default='release', choices=['debug', 'release'])
    ap.add_argument('--pairs', type=int, default=3, help='measured Fortran/C++ pairs (default 3)')
    ap.add_argument('--warmup', type=int, default=1, help='discarded pairs (default 1)')
    ap.add_argument('--omp-threads', type=int, default=1, help='OMP_NUM_THREADS (default 1)')
    ap.add_argument('--cpu-pin', default='', help="taskset CPU list, e.g. '2-5'")
    ap.add_argument('--perf-stat', action='store_true', help='collect hardware counters')
    ap.add_argument('--min-case-ms', type=float, default=50.0,
                    help='exclude cases shorter than this in Fortran from per-case ratios')
    ap.add_argument('--allow-flag-mismatch', action='store_true',
                    help='report even when the two builds are not flag-compatible')
    ap.add_argument('--json-out', default='', help='write the full result as JSON')
    ap.add_argument('--timeout', type=int, default=7200)
    ap.add_argument('--_run-one', dest='run_one', choices=['fortran', 'cpp'], help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if args.run_one:
        result = run_one(args.config, args.mode, args.run_one, args.timeout)
        print(RESULT_PREFIX + json.dumps(result))
        return 0

    from edd import bench_metrics

    ctx = _load_context(args.config, args.mode)
    fflags, cxxflags = effective_flags(ctx)
    problems = check_build_parity(fflags, cxxflags)
    meta: dict[str, Any] = {
        'corpus': Path(args.config).stem, 'mode': args.mode,
        'fflags': fflags, 'cxxflags': cxxflags,
        'parity_problems': problems, 'omp_threads': args.omp_threads,
        'pairs': args.pairs, 'warmup': args.warmup, 'cpu_pin': args.cpu_pin,
    }
    if problems and not args.allow_flag_mismatch:
        summary: dict[str, Any] = {
            'valid': False,
            'invalid_reason': 'builds are not comparable: ' + '; '.join(problems),
        }
    else:
        env = dict(os.environ)
        for var in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
            env[var] = str(args.omp_threads)
        order: list[tuple[str, bool]] = []
        for i in range(args.warmup + args.pairs):
            first, second = ('fortran', 'cpp') if i % 2 == 0 else ('cpp', 'fortran')
            measured = i >= args.warmup
            order += [(first, measured), (second, measured)]
        fort_runs: list[dict[str, Any]] = []
        cpp_runs: list[dict[str, Any]] = []
        for side, measured in order:
            print(f"[corpus_perf] {'run ' if measured else 'warmup'} {side}", file=sys.stderr, flush=True)
            result = _measure(args, side, env)
            if measured:
                (fort_runs if side == 'fortran' else cpp_runs).append(result)
        summary = bench_metrics.compute_paired_perf_summary(
            fort_runs, cpp_runs, min_case_seconds=args.min_case_ms / 1000.0)
        meta['runs'] = {'fortran': fort_runs, 'cpp': cpp_runs}
        errors = [r['error'] for r in (*fort_runs, *cpp_runs) if r.get('error')]
        if not summary.get('valid') and errors:
            summary['invalid_reason'] += f' (worker error: {errors[0].strip()[-300:]})'

    print(render_markdown(summary, meta))
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps({'meta': meta, 'summary': summary}, indent=2), encoding='utf-8')
    return 0 if summary.get('valid') else 1


if __name__ == '__main__':
    sys.exit(main())
