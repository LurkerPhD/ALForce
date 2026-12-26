#!/usr/bin/env python3
"""scripts_v2/corpus_perf.py — paired Fortran / C++ performance of one corpus.

A single total-time ratio is not a performance measurement: it hides one case
that is 30x slower behind fifty that are equal, it says nothing about memory,
and when the Fortran side was merely reused from an old session it is not even
a ratio of the same thing.  This tool takes the corpus's own suite, runs it
against BOTH builds in the same session in alternating order, archives the
result in ``.alforce/state.db`` (table ``perf_profiles``) and writes an artifact
bundle.  There are two profiles, chosen by what the question needs:

  simple    (default)  Phase 1 only: clean alternating timing, wall / user /
                       sys / CPU utilization, per-case table, peak RSS and the
                       other OS resource counters, environment and build
                       fingerprint.  Nothing is sampled, so nothing perturbs
                       the timing.
  detailed             Phase 1, then — as SEPARATE runs that never contribute
                       to a timing — Phase 2 hardware counters (``perf stat``)
                       and Phase 3 sampled hotspots with call stacks
                       (``perf record``).

It never builds and never converts: it measures what ``origin_<mode>`` and
``curr`` already are.  It refuses to print a ratio (``valid: false``) when a
run failed, when the runs did not execute the same cases, or when the builds
are not flag-compatible.  An invalid run is still archived, with its reason.

Usage:
  python3 scripts_v2/corpus_perf.py -c configs/f2c_mystran.json
  python3 scripts_v2/corpus_perf.py -c configs/f2c_mystran.json --profile detailed
  python3 scripts_v2/corpus_perf.py --history --corpus mystran --limit 10
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scripts_v2  # noqa: E402,F401  (bootstraps the ALCorpora submodule path)

REPO_ROOT = Path(__file__).resolve().parent.parent
RESULT_PREFIX = 'F2C_PERF_RESULT '
_OPT_RE = re.compile(r'(?<![\w-])-O(?:[0-3sgz]|fast)\b')
_ALIGN_FLAG = '-falign-functions=64'

#: perf event name -> key in the archived counter dict.
_PERF_KEYS = {
    'instructions': 'instructions',
    'cycles': 'cycles',
    'branches': 'branches',
    'branch-misses': 'branch_misses',
    'cache-references': 'cache_references',
    'cache-misses': 'cache_misses',
    'L1-dcache-loads': 'l1d_loads',
    'L1-dcache-load-misses': 'l1d_load_misses',
    'dTLB-load-misses': 'dtlb_load_misses',
    'stalled-cycles-frontend': 'stalled_cycles_frontend',
    'task-clock': 'task_clock_ms',
    'context-switches': 'context_switches',
    'cpu-migrations': 'cpu_migrations',
    'page-faults': 'page_faults',
}
#: A CPU has few programmable counters, so asking for all of them at once makes
#: the kernel time-multiplex and scale them.  Each group fits the hardware and
#: is measured in its own run; ``cycles`` is repeated where a rate needs it.
_STAT_GROUPS: tuple[tuple[str, ...], ...] = (
    ('instructions', 'cycles', 'branches', 'branch-misses',
     'task-clock', 'context-switches', 'cpu-migrations', 'page-faults'),
    ('cache-references', 'cache-misses', 'L1-dcache-loads', 'L1-dcache-load-misses'),
    ('dTLB-load-misses', 'stalled-cycles-frontend', 'cycles'),
)
_EVENT_NAMES_LONGEST_FIRST = sorted(_PERF_KEYS, key=len, reverse=True)

_REPORT_LINE_RE = re.compile(r'^\s*([\d.]+)%\s+(\S+)\s+\[(.)\]\s+(.+?)\s*$')
_FRAME_RE = re.compile(r'^\s+(?:[0-9a-fA-F]+\s+)?(.+?)(?:\+0x[0-9a-fA-F]+)?(?:\s+\(.*\))?\s*$')
_STEP_RUN_RE = re.compile(r'^\[RUN\s*\]\s+(\S+)')
_STEP_DONE_RE = re.compile(r'^\[DONE\]\s+(\S+)')
_PARSED_RE = re.compile(r'Parsed\s+(\d+)/(\d+)\s+file\(s\)')
_GENERATED_RE = re.compile(r'Generated\s+(\d+)\s+file\(s\),\s+(\d+)\s+error\(s\)')
_HIR_RE = re.compile(r'\[HIR\]\s+(\d+)\s+entities,\s+(\d+)\s+nodes,\s+(\d+)\s+storage\s+plans')
_PASS_RE = re.compile(
    r'\[pass\]\s+(\S+)\s+([0-9]+(?:\.[0-9]+)?)s\s+rss=([0-9]+(?:\.[0-9]+)?)MB\s+peak=([0-9]+(?:\.[0-9]+)?)MB'
)


# ── build parity ──────────────────────────────────────────────────────────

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
    elif f_opt in (None, '-O0'):
        problems.append(f'unoptimized build: Fortran {f_opt or "NONE"}, C++ {c_opt or "NONE"}')
    for side, flags in (('Fortran', fflags), ('C++', cxxflags)):
        if _ALIGN_FLAG not in (flags or ''):
            problems.append(f'{side} flags lack {_ALIGN_FLAG}')
    return problems


def inspect_build_ninja_flags(build_dir: Path | str, *, side: str) -> str | None:
    """Inspect actual compile commands in ``<build_dir>/build/build.ninja``.

    Returns a canonical flag summary (actual optimization level(s) plus
    ``-falign-functions=64`` ONLY when every compiled unit carries it), or
    ``None`` when ``build.ninja`` does not exist or has no matching compile
    commands.
    """
    ninja_file = Path(build_dir) / 'build' / 'build.ninja'
    if not ninja_file.is_file():
        return None
    try:
        text = ninja_file.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    drivers = ('gfortran', 'ifort', 'flang') if side == 'fortran' else ('g++', 'clang++', 'icpc')
    cmds = [
        ln for ln in text.splitlines()
        if ' -c ' in ln and any(drv in ln for drv in drivers)
    ]
    if not cmds:
        return None
    opts: list[str] = []
    seen_opts: set[str] = set()
    all_aligned = True
    has_debug = False
    for cmd in cmds:
        found = _OPT_RE.findall(cmd)
        lvl = found[-1] if found else '-O0'
        if lvl not in seen_opts:
            seen_opts.add(lvl)
            opts.append(lvl)
        if _ALIGN_FLAG not in cmd:
            all_aligned = False
        if re.search(r'(^|\s)-g(?:\d)?(\s|$)', cmd):
            has_debug = True
    # Put lowest opt level last if mixed so _opt_level() surfaces the weakest
    # optimization level rather than hiding -O0 behind -O2.
    order = {'-O0': 0, '-Og': 1, '-Os': 2, '-Oz': 2, '-O1': 3, '-O2': 4, '-O3': 5, '-Ofast': 6}
    opts.sort(key=lambda o: (-order.get(o, 10), o))
    parts = list(opts)
    if has_debug:
        parts.append('-g')
    if all_aligned:
        parts.append(_ALIGN_FLAG)
    return ' '.join(parts)


def effective_flags(ctx: Any) -> tuple[str, str]:
    """The flags both builds were really compiled with.

    Inspects the actual ``build.ninja`` in ``origin_dir`` and ``build_curr``
    first so stale or unoptimized builds cannot hide behind default mode flags.
    Falls back to ``ctx.fflags`` / ``ctx.cxxflags`` + ``policy_flags`` only
    when no ``build.ninja`` is present (e.g. unit tests with synthetic ctx).
    """
    origin_dir = getattr(ctx, 'origin_dir', None)
    build_curr = getattr(ctx, 'build_curr', None)
    f_real = inspect_build_ninja_flags(origin_dir, side='fortran') if origin_dir else None
    c_real = inspect_build_ninja_flags(build_curr, side='cpp') if build_curr else None
    policy = ' '.join(str(f) for f in (getattr(ctx.builder.layout, 'policy_flags', ()) or ()))
    f_fallback = f'{ctx.fflags} {policy}'.strip()
    c_fallback = f'{ctx.cxxflags} {policy}'.strip()
    return (f_real if f_real is not None else f_fallback,
            c_real if c_real is not None else c_fallback)


# ── context and the isolated worker ────────────────────────────────────────

def _load_context(config_path: str, mode: str) -> Any:
    from edd.store import resolve_corpus
    from orch.ctx_shim import CtxShim, WorkflowConfig

    wf_cfg = WorkflowConfig(
        config_path=str(Path(config_path).resolve()),
        repo_root=str(REPO_ROOT),
        db_path=str(REPO_ROOT / '.alforce' / 'state.db'),
        corpus=resolve_corpus('', str(Path(config_path).resolve())),
        mode=mode,
        extra_args={'all_cpp': True},
    )
    return CtxShim.from_config(wf_cfg, resolve_plan=True, load_deps=False)


def run_one(config_path: str, mode: str, side: str, timeout: int) -> dict[str, Any]:
    """Run the corpus suite once against one build, in THIS process tree.

    Executed in a fresh interpreter per measurement so that the
    ``RUSAGE_CHILDREN`` figures describe exactly the processes this one run
    started — ``ru_maxrss`` is then the peak of the heaviest of them, not a
    high-water mark inherited from an earlier run.
    """
    from alcorpora.verify import reference as bench
    from edd import bench_metrics

    ctx = _load_context(config_path, mode)
    # Raise soft RLIMIT_STACK to hard limit (e.g. unlimited) so gfortran
    # -fopenmp binaries (whose -frecursive puts large arrays on stack, as in
    # fftpack bench02_zfft) do not crash on the default 8 MiB soft stack.
    try:
        soft_stk, hard_stk = resource.getrlimit(resource.RLIMIT_STACK)
        if hard_stk == resource.RLIM_INFINITY or soft_stk < hard_stk:
            resource.setrlimit(resource.RLIMIT_STACK, (hard_stk, hard_stk))
    except (OSError, ValueError):
        pass
    build_dir = Path(ctx.origin_dir if side == 'fortran' else ctx.build_curr)
    t0 = time.monotonic()
    out, ok = bench.run_benchmark_suite(
        None, timeout=timeout, cfg=ctx.cfg,
        origin_dir=ctx.origin_dir, build_dir=build_dir,
    )
    wall = time.monotonic() - t0
    metrics = bench_metrics.parse_bench_metrics(out, build_dir, wall_seconds=wall)
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    metrics['ok'] = bool(ok)
    metrics['user_seconds'] = usage.ru_utime
    metrics['sys_seconds'] = usage.ru_stime
    metrics['peak_rss_kb'] = int(usage.ru_maxrss)
    metrics['rusage'] = {
        'minflt': usage.ru_minflt, 'majflt': usage.ru_majflt,
        'nvcsw': usage.ru_nvcsw, 'nivcsw': usage.ru_nivcsw,
        'inblock': usage.ru_inblock, 'oublock': usage.ru_oublock,
    }
    return metrics


# ── perf output parsing ───────────────────────────────────────────────────

def _event_key(event_field: str) -> str | None:
    """Map a ``perf stat`` event column (``instructions:u``, ``cpu_core/cycles/``)."""
    for name in _EVENT_NAMES_LONGEST_FIRST:
        if name in event_field:
            return _PERF_KEYS[name]
    return None


def _parse_perf_stat(stderr: str) -> dict[str, float] | None:
    """Read ``perf stat -x,`` CSV lines: ``value,unit,event,run_time,pct,...``."""
    counters: dict[str, float] = {}
    for line in stderr.splitlines():
        parts = line.split(',')
        if len(parts) < 3:
            continue
        key = _event_key(parts[2])
        if key is None:
            continue
        try:
            counters[key] = float(parts[0])
        except ValueError:
            continue  # "<not counted>" / "<not supported>"
    return counters or None


def _min_running_pct(stderr: str) -> float | None:
    """Smallest share of the run during which any counter was actually counting."""
    pcts: list[float] = []
    for line in stderr.splitlines():
        parts = line.split(',')
        if len(parts) >= 5 and _event_key(parts[2]) is not None:
            try:
                float(parts[0])
                pcts.append(float(parts[4]))
            except ValueError:
                continue
    return min(pcts) if pcts else None


def _parse_perf_report_top(stdout: str, limit: int = 25) -> list[dict[str, Any]]:
    """Top symbols from ``perf report --stdio --no-children --fields overhead,dso,symbol``."""
    rows: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        m = _REPORT_LINE_RE.match(line)
        if m:
            symbol = re.sub(r'(?:\s+-)+\s*$', '', m.group(4)).strip()
            rows.append({
                'overhead_pct': float(m.group(1)), 'dso': m.group(2),
                'kind': m.group(3), 'symbol': symbol,
            })
    rows.sort(key=lambda r: -r['overhead_pct'])
    return rows[:limit]


def _fold_perf_script(stdout: str) -> str:
    """Fold ``perf script -F ip,sym`` samples into ``outer;...;leaf count`` lines.

    ``perf script`` prints each sample's frames innermost-first, one per line,
    samples separated by a blank line.  The folded form (one line per distinct
    stack, outermost first) is what flame-graph tools read.  Output is sorted,
    so the same input always yields the same bytes.
    """
    counts: dict[str, int] = {}
    frames: list[str] = []

    def flush() -> None:
        if frames:
            stack = ';'.join(reversed(frames))
            counts[stack] = counts.get(stack, 0) + 1
            frames.clear()

    for line in stdout.splitlines():
        if not line.strip():
            flush()
        elif line[0] in ' \t':
            m = _FRAME_RE.match(line)
            if m and m.group(1):
                frames.append(m.group(1).strip())
    flush()
    return ''.join(f'{stack} {n}\n' for stack, n in sorted(counts.items()))


# ── environment and build fingerprint ─────────────────────────────────────

def _git(*argv: str) -> str:
    try:
        return subprocess.run(
            ['git', *argv], cwd=str(REPO_ROOT), capture_output=True, text=True, check=False,
        ).stdout.strip()
    except OSError:
        return ''


def _first_line(*argv: str) -> str:
    try:
        out = subprocess.run(list(argv), capture_output=True, text=True, check=False)
    except OSError:
        return ''
    return (out.stdout or out.stderr).splitlines()[0] if (out.stdout or out.stderr) else ''


def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding='utf-8', errors='replace').strip()
    except OSError:
        return ''


def collect_env() -> dict[str, Any]:
    """Facts about the session that decide whether a timing can be trusted."""
    meminfo: dict[str, float] = {}
    for line in _read('/proc/meminfo').splitlines():
        key, _, rest = line.partition(':')
        try:
            meminfo[key] = float(rest.split()[0]) / 1024.0
        except (ValueError, IndexError):
            continue
    cpu_model = next(
        (ln.split(':', 1)[1].strip() for ln in _read('/proc/cpuinfo').splitlines()
         if ln.startswith('model name')), '')
    load = os.getloadavg()
    return {
        'git_commit': _git('rev-parse', '--short', 'HEAD'),
        'git_branch': _git('rev-parse', '--abbrev-ref', 'HEAD'),
        'git_dirty': bool(_git('status', '--porcelain', '-uno')),
        'cpu_model': cpu_model,
        'cpu_count': os.cpu_count() or 1,
        'scaling_governor': _read('/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor'),
        'perf_event_paranoid': _read('/proc/sys/kernel/perf_event_paranoid'),
        'loadavg_1m': load[0], 'loadavg_5m': load[1], 'loadavg_15m': load[2],
        'mem_avail_mb': meminfo.get('MemAvailable'),
        'swap_used_mb': meminfo.get('SwapTotal', 0.0) - meminfo.get('SwapFree', 0.0),
        'kernel': platform.release(),
        'python': platform.python_version(),
        'gfortran': _first_line('gfortran', '--version'),
        'gxx': _first_line('g++', '--version'),
        'perf': _first_line('perf', '--version'),
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _count_lines(root: Path, suffixes: tuple[str, ...]) -> int | None:
    if not root.is_dir():
        return None
    total = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != '.f2c_work']
        for name in filenames:
            if name.endswith(suffixes):
                try:
                    with open(os.path.join(dirpath, name), 'rb') as fh:
                        total += sum(1 for _ in fh)
                except OSError:
                    continue
    return total


def collect_binaries(ctx: Any) -> dict[str, Any]:
    """Size and digest of the two products, and the size of the generated C++.

    Only a corpus whose build has ONE product named by its builder has a
    binary to fingerprint; for the others the fields stay empty rather than
    guessing which of many test executables stands for the corpus.
    """
    info: dict[str, Any] = {}
    name = getattr(ctx.builder, 'BINARY_NAME', '') or ''
    paths = {
        'fort': Path(ctx.origin_dir) / 'bin' / name,
        'cpp': Path(ctx.build_curr) / 'bin' / name,
    }
    for side, path in paths.items():
        if name and path.is_file():
            info[f'{side}_binary_bytes'] = path.stat().st_size
            info[f'{side}_binary_sha256'] = _sha256(path)
    if info.get('fort_binary_bytes') and info.get('cpp_binary_bytes'):
        info['binary_size_ratio'] = info['cpp_binary_bytes'] / info['fort_binary_bytes']
    info['cpp_loc'] = _count_lines(
        Path(ctx.target_dir) / 'cpp_candidates', ('.cpp', '.h', '.hpp'))
    try:
        from scripts_v2.build_plan import from_plan

        sources, _ = from_plan(ctx.cfg)
        info['fort_loc'] = _count_source_lines(sources)
        info['fort_files'] = len(sources)
    except Exception:
        info['fort_loc'] = None
    if info.get('fort_loc') and info.get('cpp_loc'):
        info['loc_expansion_ratio'] = info['cpp_loc'] / info['fort_loc']
    return info


def _count_source_lines(paths: list[Path]) -> int:
    total = 0
    for path in paths:
        try:
            with path.open('rb') as fh:
                total += sum(1 for _ in fh)
        except OSError:
            continue
    return total


# ── conversion efficiency profiling ──────────────────────────────────────

def _child_pids(pid: int) -> list[int]:
    try:
        raw = Path(f'/proc/{pid}/task/{pid}/children').read_text(encoding='utf-8').strip()
    except OSError:
        return []
    out: list[int] = []
    for tok in raw.split():
        try:
            out.append(int(tok))
        except ValueError:
            continue
    return out


def _proc_mem_kb(pid: int) -> tuple[int, int]:
    """Return ``(pss_kb, rss_kb)`` from ``/proc/<pid>/smaps_rollup``."""
    pss = 0
    rss = 0
    try:
        for line in Path(f'/proc/{pid}/smaps_rollup').read_text(encoding='utf-8').splitlines():
            if line.startswith('Pss:'):
                pss = int(line.split()[1])
            elif line.startswith('Rss:'):
                rss = int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return (0, 0)
    return (pss, rss)


def _proc_cpu_s(pid: int, clk_tck: int) -> float | None:
    """Return ``(utime + stime)`` seconds for *pid* from ``/proc/<pid>/stat``."""
    try:
        raw = Path(f'/proc/{pid}/stat').read_text(encoding='utf-8')
        tail = raw[raw.rfind(')') + 2:].split()
        # After comm/state: field 14 (utime) is index 11, field 15 (stime) is index 12.
        return (int(tail[11]) + int(tail[12])) / float(clk_tck)
    except (OSError, ValueError, IndexError):
        return None


def _sample_subtree(root_pid: int) -> dict[str, Any]:
    """Snapshot process count, PSS/RSS, and per-PID CPU seconds across *root_pid*'s tree."""
    clk_tck = os.sysconf('SC_CLK_TCK')
    seen: set[int] = set()
    stack = [root_pid]
    tree_pss = 0
    tree_rss = 0
    max_single_pss = 0
    pid_cpu: dict[int, float] = {}
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        pss, rss = _proc_mem_kb(pid)
        tree_pss += pss
        tree_rss += rss
        if pss > max_single_pss:
            max_single_pss = pss
        cpu = _proc_cpu_s(pid, clk_tck)
        if cpu is not None:
            pid_cpu[pid] = cpu
        stack.extend(_child_pids(pid))
    return {
        'procs': len(pid_cpu),
        'tree_pss_kb': tree_pss,
        'tree_rss_kb': tree_rss,
        'max_single_pss_kb': max_single_pss,
        'pid_cpu': pid_cpu,
    }


def _subtree_pss_kb(root_pid: int) -> int:
    """Sum ``Pss`` across *root_pid* and all of its living descendants."""
    return int(_sample_subtree(root_pid)['tree_pss_kb'])


def _parse_conversion_output(text: str) -> dict[str, Any]:
    """Extract HIR scale, file counts, and per-pass timing/RSS lines.

    Multi-batch runs spawn parallel worker processes that each emit their own
    ``Parsed`` / ``Generated`` / ``[HIR]`` summary lines; sum those counters
    across batches while preserving raw per-invocation ``passes`` entries and
    aggregating ``top_slow_passes`` / ``top_mem_passes`` by pass name.
    """
    out: dict[str, Any] = {
        'parsed_ok': None,
        'parsed_total': None,
        'files_ok': None,
        'files_err': None,
        'hir_entities': None,
        'hir_nodes': None,
        'hir_storage': None,
        'passes': [],
    }
    for line in text.splitlines():
        s = line.strip()
        m = _PARSED_RE.search(s)
        if m:
            out['parsed_ok'] = (out['parsed_ok'] or 0) + int(m.group(1))
            out['parsed_total'] = (out['parsed_total'] or 0) + int(m.group(2))
            continue
        m = _GENERATED_RE.search(s)
        if m:
            out['files_ok'] = (out['files_ok'] or 0) + int(m.group(1))
            out['files_err'] = (out['files_err'] or 0) + int(m.group(2))
            continue
        m = _HIR_RE.search(s)
        if m:
            out['hir_entities'] = (out['hir_entities'] or 0) + int(m.group(1))
            out['hir_nodes'] = (out['hir_nodes'] or 0) + int(m.group(2))
            out['hir_storage'] = (out['hir_storage'] or 0) + int(m.group(3))
            continue
        m = _PASS_RE.search(s)
        if m:
            out['passes'].append({
                'pass': m.group(1),
                'seconds': float(m.group(2)),
                'rss_mb': float(m.group(3)),
                'peak_mb': float(m.group(4)),
            })
    agg_map: dict[str, dict[str, Any]] = {}
    for row in out['passes']:
        pname = row['pass']
        entry = agg_map.get(pname)
        if entry is None:
            agg_map[pname] = {
                'pass': pname,
                'seconds': row['seconds'],
                'rss_mb': row['rss_mb'],
                'peak_mb': row['peak_mb'],
                'calls': 1,
            }
        else:
            entry['seconds'] += row['seconds']
            if row['rss_mb'] > entry['rss_mb']:
                entry['rss_mb'] = row['rss_mb']
            if row['peak_mb'] > entry['peak_mb']:
                entry['peak_mb'] = row['peak_mb']
            entry['calls'] += 1
    agg_passes = [
        {
            'pass': e['pass'],
            'seconds': round(e['seconds'], 4),
            'rss_mb': e['rss_mb'],
            'peak_mb': e['peak_mb'],
            'calls': e['calls'],
        }
        for e in agg_map.values()
    ]
    out['top_slow_passes'] = sorted(agg_passes, key=lambda r: -r['seconds'])[:10]
    out['top_mem_passes'] = sorted(agg_passes, key=lambda r: -r['peak_mb'])[:5]
    return out


def _conversion_command(ctx: Any, sources: list[Path], out_dir: Path) -> list[str]:
    """Build the exact ``run_pipeline.py`` command matching ``convert_project.run_pipeline``."""
    from scripts_v2.build_plan import corpus_root, protocol_tree

    convert_scripts = REPO_ROOT / '.github' / 'skills' / 'convert' / 'scripts'
    if str(convert_scripts) not in sys.path:
        sys.path.insert(0, str(convert_scripts))
    import convert_project  # type: ignore[import-not-found]

    cmd = [
        sys.executable, str(REPO_ROOT / 'scripts_v2' / 'run_pipeline.py'),
        '--to-step', 'transpile',
        '--fc', ctx.cfg['fc'],
        '--output-dir', str(out_dir),
        '--force',
    ]
    for inc in convert_project.conversion_include_dirs(sources, ctx.cfg):
        cmd += ['--include-dir', inc]
    for arg in ctx.cfg.get('pipeline_args', []):
        cmd.append(arg)
    if ctx.cfg.get('compile_commands'):
        cmd += ['--compile-commands', ctx.cfg['compile_commands']]
        for flag, value in (
            ('--compile-commands-tree-root', protocol_tree(ctx.cfg)),
            ('--compile-commands-corpus-root', corpus_root(ctx.cfg)),
        ):
            if value is not None:
                cmd += [flag, str(value)]
    for root in ctx.cfg.get('tree_roots') or []:
        cmd += ['--tree-root', str(root)]
    cmd += [str(s) for s in sources]
    return cmd


def run_convert_one(config_path: str, mode: str, tier: str, timeout: int) -> dict[str, Any]:
    """Convert the corpus once into a throwaway temp dir and measure time & memory."""
    from scripts_v2.build_plan import from_plan

    ctx = _load_context(config_path, mode)
    sources, _ = from_plan(ctx.cfg)
    fort_loc = _count_source_lines(sources)
    detailed = tier == 'detailed'

    env = dict(os.environ)
    env['F2C_TIME_PASSES'] = '1' if detailed else '0'
    env['PYTHONUNBUFFERED'] = '1'

    with tempfile.TemporaryDirectory(prefix='f2c_conv_perf_') as tmp:
        out_dir = Path(tmp) / 'cpp_candidates'
        cmd = _conversion_command(ctx, sources, out_dir)
        cpu_count = os.cpu_count() or 1
        step_active_count: dict[str, int] = {}
        step_window_start: dict[str, float] = {}
        step_wall_acc: dict[str, float] = {}
        step_order: list[str] = []
        active_step_stack: list[str] = []
        step_acc: dict[str, dict[str, float]] = {}
        state_lock = threading.Lock()
        active_step = 'startup'
        lines: list[str] = []
        peak_pss_kb = 0
        peak_tree_rss_kb = 0
        peak_single_pss_kb = 0
        peak_procs = 0
        pss_samples: list[int] = []
        proc_samples: list[int] = []
        timeline: list[dict[str, Any]] = []
        prev_pid_cpu: dict[int, float] = {}
        stop_evt = threading.Event()
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        t0 = time.monotonic()
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors='replace', env=env, cwd=str(REPO_ROOT),
        )

        def _poll_tree() -> None:
            nonlocal peak_pss_kb, peak_tree_rss_kb, peak_single_pss_kb, peak_procs
            last_tl = -1.0
            while not stop_evt.is_set():
                snap = _sample_subtree(proc.pid)
                now_rel = time.monotonic() - t0
                with state_lock:
                    cur_step = active_step
                t_pss = snap['tree_pss_kb']
                t_rss = snap['tree_rss_kb']
                n_procs = snap['procs']
                if t_pss > peak_pss_kb:
                    peak_pss_kb = t_pss
                if t_rss > peak_tree_rss_kb:
                    peak_tree_rss_kb = t_rss
                if snap['max_single_pss_kb'] > peak_single_pss_kb:
                    peak_single_pss_kb = snap['max_single_pss_kb']
                if n_procs > peak_procs:
                    peak_procs = n_procs
                if n_procs > 0:
                    pss_samples.append(t_pss)
                    proc_samples.append(n_procs)
                cpu_delta = 0.0
                for pid, c_val in snap['pid_cpu'].items():
                    prev = prev_pid_cpu.get(pid)
                    if prev is None:
                        cpu_delta += c_val
                    elif c_val > prev:
                        cpu_delta += c_val - prev
                    prev_pid_cpu[pid] = c_val
                sa = step_acc.setdefault(
                    cur_step,
                    {'cpu_s': 0.0, 'peak_procs': 0.0, 'peak_pss_kb': 0.0, 'peak_rss_kb': 0.0},
                )
                sa['cpu_s'] += cpu_delta
                sa['peak_procs'] = max(sa['peak_procs'], float(n_procs))
                sa['peak_pss_kb'] = max(sa['peak_pss_kb'], float(t_pss))
                sa['peak_rss_kb'] = max(sa['peak_rss_kb'], float(t_rss))
                if detailed and now_rel - last_tl >= 0.2:
                    timeline.append({
                        't_s': round(now_rel, 2),
                        'step': cur_step,
                        'procs': n_procs,
                        'tree_pss_kb': t_pss,
                        'tree_rss_kb': t_rss,
                    })
                    last_tl = now_rel
                stop_evt.wait(0.1)

        sampler = threading.Thread(target=_poll_tree, daemon=True)
        sampler.start()
        timed_out = False
        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                now = time.monotonic()
                lines.append(raw_line)
                if now - t0 > timeout:
                    timed_out = True
                    proc.kill()
                    break
                st_m = _STEP_RUN_RE.match(raw_line.strip())
                if st_m:
                    sname = st_m.group(1)
                    if sname not in step_order:
                        step_order.append(sname)
                    if step_active_count.get(sname, 0) == 0:
                        step_window_start[sname] = now
                    step_active_count[sname] = step_active_count.get(sname, 0) + 1
                    with state_lock:
                        active_step_stack.append(sname)
                        active_step = sname
                    continue
                dn_m = _STEP_DONE_RE.match(raw_line.strip())
                if dn_m:
                    sname = dn_m.group(1)
                    prev_cnt = step_active_count.get(sname, 0)
                    if prev_cnt > 0:
                        new_cnt = prev_cnt - 1
                        step_active_count[sname] = new_cnt
                        if new_cnt == 0 and sname in step_window_start:
                            step_wall_acc[sname] = (
                                step_wall_acc.get(sname, 0.0)
                                + (now - step_window_start.pop(sname))
                            )
                    with state_lock:
                        for idx in range(len(active_step_stack) - 1, -1, -1):
                            if active_step_stack[idx] == sname:
                                active_step_stack.pop(idx)
                                break
                        active_step = active_step_stack[-1] if active_step_stack else 'idle'
            rc = proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            rc = proc.wait()
        finally:
            stop_evt.set()
            sampler.join(timeout=2.0)

        t_end = time.monotonic()
        for sname, w_start in list(step_window_start.items()):
            step_wall_acc[sname] = step_wall_acc.get(sname, 0.0) + max(0.0, t_end - w_start)
        step_window_start.clear()
        steps = {s: round(step_wall_acc.get(s, 0.0), 3) for s in step_order}
        wall = t_end - t0
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        user_s = after.ru_utime - before.ru_utime
        sys_s = after.ru_stime - before.ru_stime
        cpp_loc = _count_lines(out_dir, ('.cpp', '.h', '.hpp'))

    parsed = _parse_conversion_output(''.join(lines))
    cpu_total = user_s + sys_s
    effective_cores = (cpu_total / wall) if wall > 0.0 else None
    parallel_efficiency = (effective_cores / cpu_count) if effective_cores is not None else None
    avg_pss_kb = int(sum(pss_samples) / len(pss_samples)) if pss_samples else None
    avg_procs = round(sum(proc_samples) / len(proc_samples), 2) if proc_samples else None
    pss_per_kloc = (
        (peak_pss_kb / (fort_loc / 1000.0)) if (peak_pss_kb > 0 and fort_loc > 0) else None
    )
    step_stats: dict[str, dict[str, Any]] = {}
    for sname, s_wall in steps.items():
        sa = step_acc.get(sname) or {}
        s_cpu = float(sa.get('cpu_s') or 0.0)
        s_eff = (s_cpu / s_wall) if s_wall >= 0.05 else None
        step_stats[sname] = {
            'wall_s': s_wall,
            'cpu_s': round(s_cpu, 3),
            'effective_cores': round(s_eff, 2) if s_eff is not None else None,
            'parallel_efficiency': round(s_eff / cpu_count, 4) if s_eff is not None else None,
            'peak_procs': int(sa.get('peak_procs') or 0),
            'peak_tree_pss_kb': int(sa.get('peak_pss_kb') or 0),
            'peak_tree_rss_kb': int(sa.get('peak_rss_kb') or 0),
        }
    files_ok = parsed['files_ok']
    ok = (rc == 0 and not timed_out)
    result: dict[str, Any] = {
        'ok': ok,
        'returncode': rc,
        'timed_out': timed_out,
        'tier': tier,
        'cpu_count': cpu_count,
        'files_total': len(sources),
        'files_ok': files_ok,
        'files_err': parsed['files_err'],
        'parsed_ok': parsed['parsed_ok'],
        'parsed_total': parsed['parsed_total'],
        'wall_seconds': round(wall, 3),
        'user_seconds': round(user_s, 3),
        'sys_seconds': round(sys_s, 3),
        'cpu_seconds': round(cpu_total, 3),
        'sys_pct': (sys_s / cpu_total) if cpu_total > 0.0 else None,
        'cpu_util': effective_cores,
        'effective_cores': round(effective_cores, 3) if effective_cores is not None else None,
        'parallel_efficiency': (
            round(parallel_efficiency, 4) if parallel_efficiency is not None else None
        ),
        'peak_procs': peak_procs if peak_procs > 0 else None,
        'avg_procs': avg_procs,
        'peak_rss_kb': int(after.ru_maxrss),
        'peak_tree_pss_kb': int(peak_pss_kb) if peak_pss_kb > 0 else None,
        'avg_tree_pss_kb': avg_pss_kb,
        'peak_tree_rss_kb': int(peak_tree_rss_kb) if peak_tree_rss_kb > 0 else None,
        'peak_single_proc_pss_kb': int(peak_single_pss_kb) if peak_single_pss_kb > 0 else None,
        'pss_per_kloc_kb': round(pss_per_kloc, 1) if pss_per_kloc is not None else None,
        'rusage': {
            'minflt': after.ru_minflt - before.ru_minflt,
            'majflt': after.ru_majflt - before.ru_majflt,
            'nvcsw': after.ru_nvcsw - before.ru_nvcsw,
            'nivcsw': after.ru_nivcsw - before.ru_nivcsw,
            'inblock': after.ru_inblock - before.ru_inblock,
            'oublock': after.ru_oublock - before.ru_oublock,
        },
        'fort_loc': fort_loc,
        'cpp_loc': cpp_loc,
        'loc_expansion_ratio': (cpp_loc / fort_loc) if (fort_loc and cpp_loc) else None,
        'loc_per_sec': (fort_loc / wall) if (fort_loc and wall > 0.0) else None,
        'files_per_sec': (files_ok / wall) if (files_ok and wall > 0.0) else None,
        'hir_entities': parsed['hir_entities'],
        'hir_nodes': parsed['hir_nodes'],
        'hir_storage': parsed['hir_storage'],
        'steps': steps,
        'step_stats': step_stats,
        'passes': parsed['passes'],
        'top_slow_passes': parsed['top_slow_passes'],
        'top_mem_passes': parsed['top_mem_passes'],
        'timeline': timeline,
    }
    if not ok:
        result['error_tail'] = ''.join(lines[-20:])[-600:]
    return result


def _measure_conversion(args: argparse.Namespace) -> dict[str, Any]:
    """Run conversion profiling in a fresh interpreter for clean ``RUSAGE_CHILDREN``."""
    cmd = [
        sys.executable, str(Path(__file__).resolve()),
        '-c', args.config, '--mode', args.mode, '--profile', args.profile,
        '--timeout', str(args.timeout), '--_run-convert',
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, errors='replace')
    for line in proc.stdout.splitlines():
        if line.startswith(RESULT_PREFIX):
            return json.loads(line[len(RESULT_PREFIX):])
    return {'ok': False, 'error_tail': (proc.stderr or proc.stdout)[-400:]}


# ── measurement ───────────────────────────────────────────────────────────

def _spawn(
    args: argparse.Namespace, side: str, env: dict[str, str], wrapper: list[str],
) -> subprocess.CompletedProcess[str]:
    inner = [
        sys.executable, str(Path(__file__).resolve()),
        '-c', args.config, '--mode', args.mode,
        '--timeout', str(args.timeout), '--_run-one', side,
    ]
    cmd: list[str] = []
    if args.cpu_pin:
        cmd += ['taskset', '-c', args.cpu_pin]
    cmd += wrapper + inner
    return subprocess.run(cmd, capture_output=True, text=True, env=env, errors='replace')


def _result_of(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    for line in proc.stdout.splitlines():
        if line.startswith(RESULT_PREFIX):
            return json.loads(line[len(RESULT_PREFIX):])
    return {
        'ok': False, 'failed': 1, 'cases': {},
        'error': (proc.stderr or proc.stdout)[-400:],
    }


def _measure(args: argparse.Namespace, side: str, env: dict[str, str]) -> dict[str, Any]:
    """Phase 1: one clean run.  No wrapper, so nothing observes or slows it."""
    return _result_of(_spawn(args, side, env, []))


def _measure_stat_group(
    args: argparse.Namespace, side: str, env: dict[str, str], events: tuple[str, ...],
) -> tuple[dict[str, float] | None, float | None]:
    """Phase 2: one run under ``perf stat`` for one counter group."""
    wrapper = ['perf', 'stat', '-x,', '-e', ','.join(events), '--']
    proc = _spawn(args, side, env, wrapper)
    return _parse_perf_stat(proc.stderr), _min_running_pct(proc.stderr)


def _measure_profile(
    args: argparse.Namespace, side: str, env: dict[str, str], out_dir: Path,
) -> tuple[list[dict[str, Any]], str, str]:
    """Phase 3: one run under ``perf record``; returns (top, report text, folded)."""
    data = out_dir / f'perf_{side}.data'
    wrapper = [
        'perf', 'record', '-q', '-F', str(args.record_freq), '-e', 'cycles:u',
        '--call-graph', 'dwarf,8192', '-o', str(data), '--',
    ]
    _spawn(args, side, env, wrapper)
    if not data.is_file():
        return [], '', ''
    report = subprocess.run(
        ['perf', 'report', '-i', str(data), '--stdio', '--no-children',
         '--percent-limit', '0.3', '--fields', 'overhead,dso,symbol', '-g', 'none'],
        capture_output=True, text=True, errors='replace', check=False).stdout
    script = subprocess.run(
        ['perf', 'script', '-i', str(data), '-F', 'ip,sym'],
        capture_output=True, text=True, errors='replace', check=False).stdout
    top = _parse_perf_report_top(report)
    folded = _fold_perf_script(script)
    if not args.keep_perf_data:
        data.unlink(missing_ok=True)
    return top, report, folded


# ── reporting ─────────────────────────────────────────────────────────────

def render_markdown(summary: dict[str, Any], meta: dict[str, Any]) -> str:
    """Render the profile as a short report."""
    lines = [
        f"# Corpus performance — {meta['corpus']} ({meta['mode']}, {meta.get('tier', 'simple')})",
        '',
        f"build parity: {'OK' if not meta['parity_problems'] else 'MISMATCH'}",
    ]
    for problem in meta['parity_problems']:
        lines.append(f'  - {problem}')
    lines.append(f"flags  Fortran: `{meta['fflags']}`  C++: `{meta['cxxflags']}`")
    lines.append(
        f"env    OMP_NUM_THREADS={meta['omp_threads']}  pairs={meta['pairs']}  "
        f"warmup={meta['warmup']}  cpu-pin={meta['cpu_pin'] or '-'}")
    env = meta.get('env') or {}
    if env:
        lines.append(
            f"host   {env.get('cpu_model', '?')}  governor={env.get('scaling_governor') or '?'}  "
            f"load={env.get('loadavg_1m', 0):.1f}  commit={env.get('git_commit')}"
            f"{'+dirty' if env.get('git_dirty') else ''}")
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

    res = summary['resources']
    f_r, c_r = res['fortran'], res['cpp']
    lines += ['', '## B. OS resources (per side: Fortran | C++)']
    lines.append(
        f"- wall {fmt(f_r['wall_median'], '.2f')}s | {fmt(c_r['wall_median'], '.2f')}s "
        f"(ratio {fmt(res['wall_ratio'])}x), user {fmt(f_r['user_median'], '.2f')}s | "
        f"{fmt(c_r['user_median'], '.2f')}s, sys {fmt(f_r['sys_median'], '.2f')}s | "
        f"{fmt(c_r['sys_median'], '.2f')}s")
    lines.append(
        f"- CPU utilization {fmt(f_r['cpu_util'] and 100 * f_r['cpu_util'], '.0f')}% | "
        f"{fmt(c_r['cpu_util'] and 100 * c_r['cpu_util'], '.0f')}%, "
        f"sys share {fmt(f_r['sys_pct'] and 100 * f_r['sys_pct'], '.1f')}% | "
        f"{fmt(c_r['sys_pct'] and 100 * c_r['sys_pct'], '.1f')}%")
    lines.append(
        f"- page faults minor {fmt(f_r['minflt'], '.0f')} | {fmt(c_r['minflt'], '.0f')}, "
        f"major {fmt(f_r['majflt'], '.0f')} | {fmt(c_r['majflt'], '.0f')}; "
        f"context switches vol {fmt(f_r['nvcsw'], '.0f')} | {fmt(c_r['nvcsw'], '.0f')}, "
        f"invol {fmt(f_r['nivcsw'], '.0f')} | {fmt(c_r['nivcsw'], '.0f')}")
    rss_f, rss_c = summary['peak_rss_kb_fortran'], summary['peak_rss_kb_cpp']
    lines.append(
        f"- peak RSS (heaviest process) {fmt(rss_f and rss_f / 1024, '.1f')} MiB | "
        f"{fmt(rss_c and rss_c / 1024, '.1f')} MiB, ratio {fmt(summary['peak_rss_ratio'], '.2f')}x")

    perf = summary.get('perf_stat')
    lines += ['', '## C. Hardware counters (separate runs, detailed profile)']
    if perf:
        lines.append(
            f"- instructions {fmt(perf['instructions_ratio'])}x, cycles {fmt(perf['cycles_ratio'])}x, "
            f"IPC {fmt(perf['ipc_fortran'], '.2f')} -> {fmt(perf['ipc_cpp'], '.2f')}")
        lines.append(
            f"- branch-misses {fmt(perf.get('branch_miss_ratio'))}x "
            f"(rate {fmt(perf.get('branch_miss_rate_fortran') and 100 * perf['branch_miss_rate_fortran'], '.2f')}% -> "
            f"{fmt(perf.get('branch_miss_rate_cpp') and 100 * perf['branch_miss_rate_cpp'], '.2f')}%), "
            f"LLC-misses {fmt(perf.get('cache_miss_ratio'))}x, "
            f"L1d-misses {fmt(perf.get('l1d_miss_ratio'))}x, dTLB-misses {fmt(perf.get('dtlb_miss_ratio'))}x, "
            f"frontend stalls {fmt(perf.get('frontend_stall_ratio'))}x")
    else:
        lines.append('- not measured (use --profile detailed, or --perf-stat; needs `perf`)')

    hot = meta.get('hotspots') or {}
    if hot.get('fortran') or hot.get('cpp'):
        lines += ['', '## D. Hotspots (sampled cycles, separate run; top 8)']
        for side in ('fortran', 'cpp'):
            lines.append(f'- {side}:')
            for row in (hot.get(side) or [])[:8]:
                lines.append(f"  - {row['overhead_pct']:5.1f}%  {row['symbol']}  [{row['dso']}]")

    warnings = summary.get('hygiene_warnings') or []
    conv = meta.get('convert') or {}
    if conv:
        lines += ['', '## E. Conversion efficiency (Fortran -> C++)']
        if conv.get('ok') is not None:
            lines.append(
                f"- status: {'OK' if conv.get('ok') else 'FAIL'}  "
                f"files: {conv.get('files_ok')}/{conv.get('files_total')} "
                f"(errors: {conv.get('files_err')})")
            lines.append(
                f"- wall {fmt(conv.get('wall_seconds'), '.2f')}s, "
                f"user {fmt(conv.get('user_seconds'), '.2f')}s, "
                f"sys {fmt(conv.get('sys_seconds'), '.2f')}s "
                f"(sys share {fmt(conv.get('sys_pct') and 100 * conv['sys_pct'], '.1f')}%)")
            lines.append(
                f"- parallelism: {fmt(conv.get('effective_cores'), '.2f')} / "
                f"{conv.get('cpu_count') or '?'} effective cores "
                f"({fmt(conv.get('parallel_efficiency') and 100 * conv['parallel_efficiency'], '.1f')}%), "
                f"procs peak={conv.get('peak_procs') or '-'} avg={fmt(conv.get('avg_procs'), '.1f')}")
            lines.append(
                f"- throughput: {fmt(conv.get('loc_per_sec'), '.0f')} LOC/s, "
                f"{fmt(conv.get('files_per_sec'), '.2f')} files/s; "
                f"LOC {conv.get('fort_loc')} -> {conv.get('cpp_loc')} "
                f"({fmt(conv.get('loc_expansion_ratio'), '.2f')}x)")
            c_rss = conv.get('peak_rss_kb')
            c_pss = conv.get('peak_tree_pss_kb')
            c_apss = conv.get('avg_tree_pss_kb')
            c_trss = conv.get('peak_tree_rss_kb')
            c_pkl = conv.get('pss_per_kloc_kb')
            lines.append(
                f"- memory: peak child RSS {fmt(c_rss and c_rss / 1024, '.1f')} MiB, "
                f"tree PSS peak {fmt(c_pss and c_pss / 1024, '.1f')} / "
                f"avg {fmt(c_apss and c_apss / 1024, '.1f')} MiB "
                f"({fmt(c_pkl and c_pkl / 1024, '.1f')} MiB/kLOC), "
                f"peak tree RSS {fmt(c_trss and c_trss / 1024, '.1f')} MiB")
            cru = conv.get('rusage') or {}
            if cru:
                lines.append(
                    f"- page faults minor {cru.get('minflt', '-')}, major {cru.get('majflt', '-')}; "
                    f"context switches vol {cru.get('nvcsw', '-')}, invol {cru.get('nivcsw', '-')}")
            if conv.get('hir_entities') is not None:
                lines.append(
                    f"- HIR: {conv.get('hir_entities')} entities, "
                    f"{conv.get('hir_nodes')} nodes, {conv.get('hir_storage')} storage plans")
            if conv.get('step_stats'):
                lines.append('- steps (wall | cpu | eff_cores | peak_procs | peak_PSS):')
                for k, ss in conv['step_stats'].items():
                    s_pss = (ss.get('peak_tree_pss_kb') or 0) / 1024.0
                    lines.append(
                        f"  - {k:<10} {ss.get('wall_s', 0):6.2f}s | {ss.get('cpu_s', 0):6.2f}s | "
                        f"{fmt(ss.get('effective_cores'), '.2f'):>5} | "
                        f"{ss.get('peak_procs', 0):>2} | {s_pss:6.1f} MiB")
            elif conv.get('steps'):
                step_txt = ', '.join(f"{k}={v:.2f}s" for k, v in conv['steps'].items())
                lines.append(f"- steps: {step_txt}")
            if conv.get('top_slow_passes'):
                lines.append('- slowest passes:')
                for prow in conv['top_slow_passes'][:8]:
                    lines.append(
                        f"  - {prow['seconds']:6.2f}s  rss={prow['rss_mb']:.0f}MB  "
                        f"peak={prow['peak_mb']:.0f}MB  {prow['pass']}")
        elif conv.get('error_tail'):
            lines.append(f"- conversion failed: {conv['error_tail']}")

    lines += ['', '## Hygiene']
    lines += [f'- WARNING: {w}' for w in warnings] or ['- no environment warnings']
    for note in meta.get('notes') or []:
        lines.append(f'- note: {note}')
    return '\n'.join(lines)


def write_artifact_bundle(
    out_dir: Path, summary: dict[str, Any], meta: dict[str, Any], report: str,
    profiles: dict[str, tuple[str, str]] | None = None,
) -> list[str]:
    """Write the machine- and human-readable record of one profile; return file names."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    def put(name: str, text: str) -> None:
        (out_dir / name).write_text(text, encoding='utf-8')
        written.append(name)

    put('summary.json', json.dumps({'meta': meta, 'summary': summary}, indent=2, sort_keys=True))
    put('report.md', report + '\n')
    if summary.get('valid'):
        lines = ['case\tfortran_s\tcpp_s\tratio\teffective']
        for row in summary.get('cases_table') or []:
            ratio = '' if row['ratio'] is None else f"{row['ratio']:.4f}"
            lines.append(
                f"{row['case']}\t{row['fortran_s']:.4f}\t{row['cpp_s']:.4f}\t{ratio}\t"
                f"{int(row['effective'])}")
        put('cases.tsv', '\n'.join(lines) + '\n')
    for side, (report_text, folded) in (profiles or {}).items():
        put(f'profile_{side}_top.txt', report_text)
        put(f'profile_{side}.folded', folded)
    conv_passes = (meta.get('convert') or {}).get('passes') or []
    if conv_passes:
        plines = ['pass\tseconds\trss_mb\tpeak_mb']
        for prow in conv_passes:
            plines.append(
                f"{prow['pass']}\t{prow['seconds']:.4f}\t{prow['rss_mb']:.1f}\t{prow['peak_mb']:.1f}")
        put('convert_passes.tsv', '\n'.join(plines) + '\n')
    conv_tl = (meta.get('convert') or {}).get('timeline') or []
    if conv_tl:
        tlines = ['t_s\tstep\tprocs\ttree_pss_mb\ttree_rss_mb']
        for row in conv_tl:
            tlines.append(
                f"{row['t_s']:.2f}\t{row['step']}\t{row['procs']}\t"
                f"{row['tree_pss_kb'] / 1024.0:.1f}\t{row['tree_rss_kb'] / 1024.0:.1f}")
        put('convert_timeline.tsv', '\n'.join(tlines) + '\n')
    return written


def render_history(rows: list[dict[str, Any]]) -> str:
    def f(x: Any, spec: str = '.3f') -> str:
        return '-' if x is None else format(x, spec)

    head = (f"{'id':>4} {'ts':<19} {'corpus':<14} {'tier':<8} {'commit':<9} "
            f"{'valid':<5} {'cpu':>6} {'wall':>6} {'geo':>6} {'max':>6} {'rss':>5} "
            f"{'instr':>5} {'conv_s':>6} {'c_cor':>5} {'c_par':>5} {'c_pss':>6}")
    out = [head]
    for r in rows:
        c_pss = r.get('convert_peak_tree_pss_kb')
        c_pss_mb = (c_pss / 1024.0) if c_pss else None
        c_par = r.get('convert_parallel_efficiency')
        c_par_pct = (100.0 * c_par) if c_par is not None else None
        out.append(
            f"{r['id']:>4} {r['ts']:<19} {r['corpus']:<14} {r['profile_tier']:<8} "
            f"{r['git_commit']:<9} {'yes' if r['valid'] else 'NO':<5} "
            f"{f(r['cpu_ratio']):>6} {f(r['wall_ratio']):>6} {f(r['geomean_ratio']):>6} "
            f"{f(r['max_ratio']):>6} {f(r['peak_rss_ratio'], '.2f'):>5} "
            f"{f(r['instructions_ratio'], '.2f'):>5} {f(r.get('convert_wall_s'), '.1f'):>6} "
            f"{f(r.get('convert_effective_cores'), '.2f'):>5} {f(c_par_pct, '.0f'):>4}% "
            f"{f(c_pss_mb, '.0f'):>6}")
        if not r['valid']:
            out.append(f"     invalid: {r['invalid_reason']}")
    return '\n'.join(out)


# ── main ──────────────────────────────────────────────────────────────────

def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('-c', '--config', help='corpus config (configs/f2c_*.json)')
    ap.add_argument('-m', '--mode', default='release', choices=['debug', 'release'])
    ap.add_argument('--profile', default='simple', choices=['simple', 'detailed'],
                    help='simple: clean timing + OS resources; detailed: + counters + hotspots')
    ap.add_argument('--pairs', type=int, default=3, help='measured Fortran/C++ pairs (default 3)')
    ap.add_argument('--warmup', type=int, default=1, help='discarded pairs (default 1)')
    ap.add_argument('--omp-threads', type=int, default=1, help='OMP_NUM_THREADS (default 1)')
    ap.add_argument('--cpu-pin', default='', help="taskset CPU list, e.g. '2-5'")
    ap.add_argument('--perf-stat', action='store_true',
                    help='add the hardware-counter phase to a simple profile')
    ap.add_argument('--record-freq', type=int, default=499, help='perf record sampling Hz')
    ap.add_argument('--keep-perf-data', action='store_true', help='keep raw perf.data files')
    ap.add_argument('--min-case-ms', type=float, default=50.0,
                    help='exclude cases shorter than this in Fortran from per-case ratios')
    ap.add_argument('--allow-flag-mismatch', action='store_true',
                    help='report even when the two builds are not flag-compatible')
    ap.add_argument('--db', default=str(REPO_ROOT / '.alforce' / 'state.db'),
                    help='archive database (default .alforce/state.db)')
    ap.add_argument('--no-db', action='store_true', help='do not archive in the database')
    ap.add_argument('--out-dir', default='', help='artifact bundle directory')
    ap.add_argument('--no-artifacts', action='store_true', help='do not write an artifact bundle')
    ap.add_argument('--json-out', default='', help='also write the full result as JSON here')
    ap.add_argument('--timeout', type=int, default=7200)
    ap.add_argument('--skip-convert', action='store_true',
                    help='skip the isolated Fortran->C++ conversion efficiency run')
    ap.add_argument('--history', action='store_true', help='list archived profiles and exit')
    ap.add_argument('--corpus', default='', help='--history: restrict to this corpus')
    ap.add_argument('--limit', type=int, default=20, help='--history: rows to show')
    ap.add_argument('--_run-one', dest='run_one', choices=['fortran', 'cpp'], help=argparse.SUPPRESS)
    ap.add_argument('--_run-convert', dest='run_convert', action='store_true', help=argparse.SUPPRESS)
    return ap


def _history(args: argparse.Namespace) -> int:
    from edd import store as store_mod

    with store_mod.Store(args.db) as s:
        rows = s.perf_profiles.query(
            corpus=args.corpus or None,
            profile_tier=args.profile if '--profile' in sys.argv else None,
            limit=args.limit)
    print(render_history(rows))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = _build_parser()
    args = ap.parse_args(argv)

    if args.history:
        return _history(args)
    if not args.config:
        ap.error('-c/--config is required')
    if args.run_one:
        result = run_one(args.config, args.mode, args.run_one, args.timeout)
        print(RESULT_PREFIX + json.dumps(result))
        return 0
    if args.run_convert:
        result = run_convert_one(args.config, args.mode, args.profile, args.timeout)
        print(RESULT_PREFIX + json.dumps(result))
        return 0

    from edd import bench_metrics
    from edd import store as store_mod
    from edd.store import resolve_corpus

    detailed = args.profile == 'detailed'
    with_counters = detailed or args.perf_stat
    if with_counters and not shutil.which('perf'):
        ap.error('hardware counters and hotspots need `perf` on PATH')

    ctx = _load_context(args.config, args.mode)
    corpus = resolve_corpus('', str(Path(args.config).resolve()))
    fflags, cxxflags = effective_flags(ctx)
    problems = check_build_parity(fflags, cxxflags)
    env_info = collect_env()
    stamp = time.strftime('%Y%m%d-%H%M%S')
    out_dir = Path(args.out_dir) if args.out_dir else (
        REPO_ROOT / 'benchmarks' / 'perf_profiles'
        / f"{stamp}_{corpus}_{args.profile}_{env_info['git_commit']}")
    meta: dict[str, Any] = {
        'corpus': corpus, 'config': args.config, 'mode': args.mode, 'tier': args.profile,
        'fflags': fflags, 'cxxflags': cxxflags,
        'flags_hash': hashlib.sha256(f'{fflags}\0{cxxflags}'.encode()).hexdigest()[:16],
        'parity_problems': problems, 'omp_threads': args.omp_threads,
        'pairs': args.pairs, 'warmup': args.warmup, 'cpu_pin': args.cpu_pin,
        'env': env_info, 'binaries': collect_binaries(ctx), 'notes': [],
    }
    profiles: dict[str, tuple[str, str]] = {}

    if not args.skip_convert:
        print(f'[corpus_perf] conversion ({args.profile})', file=sys.stderr, flush=True)
        meta['convert'] = _measure_conversion(args)

    if problems and not args.allow_flag_mismatch:
        summary: dict[str, Any] = {
            'valid': False,
            'invalid_reason': 'builds are not comparable: ' + '; '.join(problems),
        }
    else:
        env = dict(os.environ)
        for var in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
            env[var] = str(args.omp_threads)
        # Phase 1 — clean timing: F->C, C->F, ... with the first `warmup` pairs dropped.
        fort_runs: list[dict[str, Any]] = []
        cpp_runs: list[dict[str, Any]] = []
        for i in range(args.warmup + args.pairs):
            order = ('fortran', 'cpp') if i % 2 == 0 else ('cpp', 'fortran')
            for side in order:
                measured = i >= args.warmup
                print(f"[corpus_perf] phase 1 {'run   ' if measured else 'warmup'} {side}",
                      file=sys.stderr, flush=True)
                result = _measure(args, side, env)
                if measured:
                    (fort_runs if side == 'fortran' else cpp_runs).append(result)
        meta['runs'] = {'fortran': fort_runs, 'cpp': cpp_runs}
        summary = bench_metrics.compute_paired_perf_summary(
            fort_runs, cpp_runs, min_case_seconds=args.min_case_ms / 1000.0,
            env_info=env_info, omp_threads=args.omp_threads)
        errors = [r['error'] for r in (*fort_runs, *cpp_runs) if r.get('error')]
        if not summary.get('valid') and errors:
            summary['invalid_reason'] += f' (worker error: {errors[0].strip()[-300:]})'

        if summary.get('valid') and with_counters:
            # Phase 2 — counters, one group per run, never part of a timing.
            counters: dict[str, dict[str, float]] = {'fortran': {}, 'cpp': {}}
            lowest_running = 100.0
            for g, events in enumerate(_STAT_GROUPS):
                order = ('fortran', 'cpp') if g % 2 == 0 else ('cpp', 'fortran')
                for side in order:
                    print(f'[corpus_perf] phase 2 counters group {g + 1} {side}',
                          file=sys.stderr, flush=True)
                    got, running = _measure_stat_group(args, side, env, events)
                    for key, val in (got or {}).items():
                        counters[side].setdefault(key, val)
                    if running is not None:
                        lowest_running = min(lowest_running, running)
            meta['perf_groups'] = [list(g) for g in _STAT_GROUPS]
            meta['perf_min_running_pct'] = lowest_running
            summary['perf_stat'] = bench_metrics.perf_ratios(
                [counters['fortran']], [counters['cpp']])
            if lowest_running < 95.0:
                summary['hygiene_warnings'].append(
                    f'hardware counters were multiplexed (only {lowest_running:.0f}% of the '
                    'run counted); counter values are scaled estimates')
        if summary.get('valid') and detailed:
            # Phase 3 — sampled hotspots, separate runs.
            out_dir.mkdir(parents=True, exist_ok=True)
            hotspots: dict[str, list[dict[str, Any]]] = {}
            for side in ('fortran', 'cpp'):
                print(f'[corpus_perf] phase 3 perf record {side}', file=sys.stderr, flush=True)
                top, report_text, folded = _measure_profile(args, side, env, out_dir)
                hotspots[side] = top
                profiles[side] = (report_text, folded)
            meta['hotspots'] = hotspots
            meta['record'] = {'freq_hz': args.record_freq, 'event': 'cycles:u',
                              'call_graph': 'dwarf,8192'}

    report = render_markdown(summary, meta)
    artifact_dir = ''
    if not args.no_artifacts:
        write_artifact_bundle(out_dir, summary, meta, report, profiles)
        artifact_dir = str(out_dir)
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps({'meta': meta, 'summary': summary}, indent=2, sort_keys=True),
            encoding='utf-8')
    footer = ''
    if not args.no_db:
        with store_mod.Store(args.db) as s:
            row_id = s.perf_profiles.record(
                corpus, args.mode, args.profile, summary=summary, meta=meta,
                artifact_dir=artifact_dir)
        footer += f'\narchived: perf_profiles id={row_id} in {args.db}'
    if artifact_dir:
        footer += f'\nartifacts: {artifact_dir}'
    print(report + footer)
    return 0 if summary.get('valid') else 1


if __name__ == '__main__':
    sys.exit(main())
