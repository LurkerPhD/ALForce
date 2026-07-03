#!/usr/bin/env python3
"""
f2c-workaholic — Multi-Action Fortran→C++ Pipeline
====================================================
Accepts a project JSON config. Two actions:

  f2c   — scan sources, generate f2c_state.json, run deepf2c pipeline
  siege — 1-by-1 incremental replacement: build → benchmark → update state

Usage:
    pypy3 workaholic.py -c cfg.json -a f2c --reset
    pypy3 workaholic.py -c cfg.json -a siege --resume
    pypy3 workaholic.py -c cfg.json -a f2c siege --reset
"""

from __future__ import annotations

import sys
import shutil
import subprocess
import argparse
import json
import hashlib
import os
import time
from pathlib import Path
from os import cpu_count

# ── Import skill modules ──────────────────────────────────────
_SKILLS = Path(__file__).resolve().parent.parent.parent
_BUILD_DIR   = _SKILLS / 'nastran95-build' / 'scripts'
_CONVERT_DIR = _SKILLS / 'convert' / 'scripts'
for d in (_BUILD_DIR, _CONVERT_DIR):
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))
import build_nastran95
import convert_project

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
RUN_PIPELINE = PROJECT_ROOT / 'run_pipeline.py'
BENCHMARK_SCRIPT = (
    PROJECT_ROOT / '.github' / 'skills' / 'nastran95-benchmark'
    / 'scripts' / 'benchmark.py')

STATE_FILE = 'f2c_state.json'

_C = {
    'green': '\033[32m', 'red': '\033[31m', 'yellow': '\033[33m',
    'cyan': '\033[36m', 'bold': '\033[1m', 'reset': '\033[0m',
}

_START_TS = time.monotonic()
_STEP_TS = time.monotonic()

def _ts(step_override: float | None = None) -> str:
    """Return timestamp + step(total): ``[HH:MM:SS] +STEPs(TOTAL)``."""
    now = time.monotonic()
    step = step_override if step_override is not None else (now - _STEP_TS)
    total = now - _START_TS
    return f"[{time.strftime('%H:%M:%S')}] +{step:.1f}s({total:.1f})"


def _reset_ts() -> None:
    """Reset step timer only -- total timer keeps module-import base (consistent with build_nastran95)."""
    global _STEP_TS
    _STEP_TS = time.monotonic()


def _reset_step_ts() -> None:
    global _STEP_TS
    _STEP_TS = time.monotonic()


# ═══════════════════════════════════════════════════════════════
# Config
# ═══════════════════════════════════════════════════════════════

def load_config(config_path: Path) -> dict:
    """Load pipeline config JSON, resolve paths relative to its directory."""
    if not config_path.exists():
        print(f"{_ts()} {_C['red']}ERROR:{_C['reset']} config not found: {config_path}",
              file=sys.stderr)
        sys.exit(1)
    cfg = json.loads(config_path.read_text())
    cfg['_config_dir'] = config_path.resolve().parent

    # target_dir defaults to config dir
    if 'target_dir' in cfg:
        cfg['target_dir'] = Path(cfg['target_dir']).resolve()
    else:
        cfg['target_dir'] = cfg['_config_dir']

    # Resolve relative paths against config dir
    resolve = lambda p: str(cfg['_config_dir'] / p) if not Path(p).is_absolute() else p
    cfg['source_dirs'] = [resolve(d) for d in cfg.get('source_dirs', [])]
    cfg['include_dirs'] = [resolve(d) for d in cfg.get('include_dirs', [])]
    cfg.setdefault('fc', 'gfortran')
    cfg.setdefault('pipeline_args', [])
    return cfg


# ═══════════════════════════════════════════════════════════════
# Action: f2c — scan + convert
# ═══════════════════════════════════════════════════════════════

def action_f2c(cfg: dict, reset: bool = False,
               force: bool = False, targets: list[str] | None = None,
               timeout: int = 1800) -> None:
    """Scan sources, generate f2c_state.json, run pipeline."""
    _reset_ts()
    target_dir = cfg['target_dir']
    cpp_candidates = target_dir / 'cpp_candidates'
    source_dirs = cfg['source_dirs']

    # Scan
    print(f"{_ts()} Scanning source tree ...")
    all_sources = convert_project.scan_sources(source_dirs)
    stem_to_subdir = convert_project.build_stem_map(all_sources, source_dirs)
    per_dir = {}
    for s in all_sources:
        per_dir[s.parent.name] = per_dir.get(s.parent.name, 0) + 1
    dir_summary = ', '.join(f'{k}={v}' for k, v in sorted(per_dir.items()))
    print(f"{_ts()} Found {len(all_sources)} Fortran files ({dir_summary})")

    # Generate state
    state_path = target_dir / STATE_FILE
    existing = None
    if not reset and state_path.exists():
        existing = json.loads(state_path.read_text())
        n_pass = sum(1 for v in existing.get('stem_status', {}).values() if v == 'PASS')
        n_wip  = sum(1 for v in existing.get('stem_status', {}).values() if v == 'WIP')
        print(f"{_ts()} Merging with existing state ({n_pass} PASS, {n_wip} WIP)")

    state = convert_project.generate_state(all_sources, stem_to_subdir, existing)
    n_todo = sum(1 for v in state['stem_status'].values() if v == 'TODO')
    n_pass = sum(1 for v in state['stem_status'].values() if v == 'PASS')
    n_other = len(state['stem_status']) - n_todo - n_pass

    target_dir.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2) + '\n')
    print(f"{_ts()} Written {state_path} ({n_todo} TODO, {n_pass} PASS, {n_other} other)")

    # Target filter
    if targets:
        target_stems = {t.split('/', 1)[1].rsplit('.', 1)[0] if '/' in t else t.rsplit('.', 1)[0]
                        for t in targets}
        sources = [s for s in all_sources if s.stem in target_stems]
        print(f"{_ts()} Target filter: {len(sources)} of {len(all_sources)} files")
    else:
        sources = all_sources

    # Sentinel
    done_sentinel = cpp_candidates / '_pipeline_done'
    if not force and done_sentinel.exists():
        print(f"{_ts()} Pipeline already done — skipping (use --force to re-run)")
        print(f"{_C['green']}{_ts()} DONE{_C['reset']}")
        return

    if force and cpp_candidates.exists():
        print(f"{_ts()} --force: removing old cpp_candidates/ ...")
        shutil.rmtree(cpp_candidates)

    # Run pipeline
    pipeline_log = convert_project.run_pipeline(sources, cpp_candidates, cfg, timeout=timeout)
    convert_project.organize_pipeline_output(cpp_candidates, stem_to_subdir)
    done_sentinel.touch()

    # Parse & mark failures
    pipeline_failed = convert_project.parse_pipeline_failures(pipeline_log)
    if pipeline_failed and state_path.exists():
        state = json.loads(state_path.read_text())
        modified = False
        for stem in pipeline_failed:
            for key in list(state.get('stem_status', {}).keys()):
                if Path(key).stem == stem and state['stem_status'][key] not in ('PASS', 'F2C_FAIL'):
                    state['stem_status'][key] = 'F2C_FAIL'
                    modified = True
                    break
        if modified:
            state['updated'] = time.strftime('%Y-%m-%d %H:%M:%S')
            state_path.write_text(json.dumps(state, indent=2) + '\n')
            print(f"{_ts()} Marked {len(pipeline_failed)} pipeline-failed files as F2C_FAIL")

    # Summary
    categorize = []
    for src in sources:
        sub = stem_to_subdir[src.stem]
        if src.stem in pipeline_failed:
            categorize.append(src)
            continue
        if not (cpp_candidates / sub / (src.stem + '.cpp')).exists():
            categorize.append(src)

    if not targets:
        convert_project.write_failure_logs(target_dir, pipeline_failed, categorize, stem_to_subdir)

    n_ok = len(sources) - len(categorize)
    print(f"{_ts()} Converted: {n_ok} / {len(sources)} files have .cpp")
    if pipeline_failed:
        print(f"{_ts()}   (excluded {len(pipeline_failed)} pipeline [FAIL] files)")
    print(f"{_C['green']}{_ts()} F2C COMPLETE{_C['reset']}")


# ═══════════════════════════════════════════════════════════════
# Action: siege — 1-by-1 incremental replacement
# ═══════════════════════════════════════════════════════════════

def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _snapshot_py_files() -> set[str]:
    src_dir = PROJECT_ROOT / 'src'
    return {str(p) for p in src_dir.rglob('*.py') if p.is_file()}


def _symlink_or_copy(src: Path, dst: Path) -> None:
    if dst.is_symlink() or dst.exists():
        dst.unlink()
    try:
        dst.symlink_to(src.resolve())
    except OSError:
        shutil.copy2(str(src), str(dst))


def _run_copilot(stem: str, subdir: str, status: str, build_dir: Path) -> int:
    prompt_json = json.loads((PROJECT_ROOT / 'prompt.json').read_text())
    copilot_env = dict(prompt_json.get('copilot_env', {}))
    key = f"{subdir}/{stem}"
    prompt = '\n'.join(prompt_json['nastran']).format(key=key)
    env = {**os.environ, **copilot_env}
    cmd = ["copilot", "--allow-all-tools", "--resume", "-p", prompt]
    print(f"    [{_C['cyan']}copilot{_C['reset']}] Invoking nastran-debug for {key} ...")
    proc = subprocess.run(cmd, env=env, cwd=PROJECT_ROOT)
    result = 'PASS' if proc.returncode == 0 else 'FAIL'
    print(f"    [{_C['cyan']}copilot{_C['reset']}] Result: {result}")
    return proc.returncode


def _reconvert_all(all_stems: set[str], cpp_candidates: Path, build_dir: Path,
                   cfg: dict) -> bool:
    """Re-run pipeline on all stems in *all_stems*."""
    if not all_stems:
        return True
    stems_list = sorted(all_stems)
    include_dirs = [Path(d) for d in cfg.get('include_dirs', [])]

    src_files: list[Path] = []
    for s in stems_list:
        subdir, fname = s.split('/', 1)
        for base in include_dirs:
            p = base / fname
            if p.exists():
                src_files.append(p)
                break

    if not src_files:
        return True

    print(f"    {_C['cyan']}[reconvert]{_C['reset']} Pipeline on {len(src_files)} files ...")
    cmd = [
        sys.executable, str(RUN_PIPELINE), '--to-step', 'generate',
        '--fc', cfg['fc'], '--output-dir', str(cpp_candidates), '--force',
    ]
    for inc in cfg.get('include_dirs', []):
        cmd += ['--include-dir', inc]
    cmd += [str(s) for s in src_files]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, cwd=PROJECT_ROOT)
    ok = proc.returncode == 0

    for s in stems_list:
        subdir, fname = s.split('/', 1)
        stem = Path(fname).stem
        for ext in ('.cpp', '.h'):
            src = cpp_candidates / f'{stem}{ext}'
            if not src.exists():
                src = cpp_candidates / subdir / f'{stem}{ext}'
            if src.exists():
                _symlink_or_copy(src, build_dir / subdir / f'{stem}{ext}')

    if not ok:
        print(f"    {_C['red']}[reconvert]{_C['reset']} Pipeline failed")
    else:
        print(f"    {_C['green']}[reconvert]{_C['reset']} OK")
    return ok


def _parse_bench_counts(output: str) -> dict:
    """Parse benchmark output into {p, diff, timeout, crash} counts."""
    result = {'p': 0, 'diff': 0, 'timeout': 0, 'crash': 0}
    for line in output.splitlines():
        s = line.strip()
        if s.startswith('TIMEOUT'):
            result['timeout'] += 1
        elif s.startswith('SLOW'):
            result['timeout'] += 1
        elif s.startswith('CRASHED'):
            result['crash'] += 1
        elif s.startswith('DIFF ') or s.startswith('DIFF\t') or s == 'DIFF':
            result['diff'] += 1
        elif s.startswith('PASS:'):
            try:
                result['p'] = int(s.split()[1])
            except (IndexError, ValueError):
                pass
    return result


def _build_and_benchmark(stem_status: dict[str, str], cfg: dict,
                         build_dir: Path, cpp_candidates: Path,
                         fflags: str, cxxflags: str, jobs: int,
                         incremental: bool = False) -> tuple[bool, str, str, float]:
    """Build + benchmark. Returns (ok, output, fail_details, bench_elapsed).

    *stem_status* is the FULL state dict — PASS+WIP use .cpp, everything else uses .f.
    """
    state = {'stem_status': stem_status}

    ok, build_output = build_nastran95._build_mixed(
        build_dir, state, jobs, fflags, cxxflags,
        clean=False, incremental=incremental,
        cpp_candidates_dir=cpp_candidates)
    if not ok:
        return False, build_output, '', 0.0

    cmd = [
        sys.executable, str(BENCHMARK_SCRIPT),
        '--build-dir', str(build_dir), '--timeout', '10', '--max-test-time', '30',
    ]
    bench_start = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, cwd=PROJECT_ROOT)
        bench_output = proc.stdout + '\n' + proc.stderr
    except subprocess.TimeoutExpired as exc:
        raw = getattr(exc, 'stdout', b'')
        if isinstance(raw, bytes):
            raw = raw.decode('utf-8', errors='replace')
        bench_output = raw or ''
        return (True, build_output + '\n' + bench_output,
                'TIMEOUT: benchmark suite total time exceeded 60s', 0.0)

    bench_elapsed = time.monotonic() - bench_start
    build_output += '\n' + bench_output

    passed = False
    fail_lines = [l.strip() for l in bench_output.splitlines()
                  if l.strip().startswith(('TIMEOUT', 'SLOW', 'CRASHED', 'DIFF'))]
    fail_details = '; '.join(fail_lines) if fail_lines else ''

    for line in bench_output.splitlines():
        s = line.strip()
        if s.startswith('FAIL:') or s.startswith('FAIL '):
            try:
                passed = int(s.split()[1]) == 0
            except (IndexError, ValueError):
                pass
            break
    if not fail_lines:
        passed = (proc.returncode == 0)
    if not passed and not fail_details:
        fail_details = 'DIFF (unknown)'
    return True, build_output, fail_details, bench_elapsed


# ── Retry-configurable states ─────────────────────────────────
# When --retry is used, these states are reset back to TODO.
# Edit this list to control which failure types get retried.
RETRY_RESET_STATES = (
    'WIP',
    'BUILD_FAIL',
    # 'TIMEOUT',
    # 'SLOW',
    # 'CRASHED',
    # 'DIFF',
)


# ── Status colors ──────────────────────────────────────────────
_STATUS_COLOR = {
    'PASS': _C['green'],
    'WIP': _C['cyan'],
    'TODO': '',
    'BUILD_FAIL': _C['red'],
    'DIFF': _C['yellow'],
    'TIMEOUT': _C['yellow'],
    'SLOW': _C['yellow'],
    'CRASHED': _C['red'],
    'F2C_FAIL': _C['red'],
    'baseline': _C['cyan'],
}
FAIL_TYPES = tuple(k for k in _STATUS_COLOR if k not in ('PASS', 'WIP', 'TODO'))


def _color_status(s: str) -> str:
    c = _STATUS_COLOR.get(s, '')
    r = _C['reset']
    return f"{c}{s}{r}" if c else s


def _color_bench_tag(tag: str) -> str:
    """Color a benchmark tag like PASS(129), CRASH(8), DIFF(2), TIMEOUT(1)."""
    r = _C['reset']
    if tag.startswith('PASS'):
        return f"{_C['green']}{tag}{r}"
    elif tag.startswith('CRASH'):
        return f"{_C['red']}{tag}{r}"
    else:
        return f"{_C['yellow']}{tag}{r}"


def _bench_color(tag: str) -> str:
    """Return color code matching a benchmark tag type."""
    if tag.startswith('PASS'):
        return _C['green']
    elif tag.startswith('CRASH'):
        return _C['red']
    else:
        return _C['yellow']


# ── Strategies ────────────────────────────────────────────────
# clean     — delete curr each iteration, full rebuild (slowest)
# overwrite — keep curr, delete only WIP .o, no latest (default)
# baseline  — copy curr→latest on PASS, keep .o in curr

def _strategy_next_key(stem_status: dict[str, str]) -> str:
    """Default strategy: pick first TODO (→WIP) or WIP."""
    for s in stem_status:
        st = stem_status[s]
        if st == 'F2C_FAIL':
            continue
        if st in ('TODO', 'WIP'):
            return s
    return ''


def action_siege(cfg: dict, jobs: int, mode: str = 'debug',
                 resume: bool = False, retry: bool = False,
                 keep_going: bool = False, copilot: bool = False,
                 no_fallback: bool = False, incremental: bool = False,
                 strategy: str = 'baseline') -> None:
    """1-by-1 incremental replacement loop.

    Strategies:
      clean     — delete curr each time, full rebuild (slowest, safest)
      overwrite — keep curr, delete only WIP .o, no latest
      baseline  — copy curr→latest on PASS, keep .o, advance WIP only
    """
    _reset_ts()
    target_dir = cfg['target_dir']
    cpp_candidates = target_dir / 'cpp_candidates'
    state_path = target_dir / STATE_FILE
    build_curr = target_dir / 'curr'
    build_latest = target_dir / 'latest'
    log_dir = target_dir / 'f2c_log'
    fflags, cxxflags = build_nastran95._get_flags(mode)

    # Load state
    if resume and state_path.exists():
        stem_status = json.loads(state_path.read_text()).get('stem_status', {})
        if retry:
            for k in list(stem_status.keys()):
                if stem_status[k] in RETRY_RESET_STATES:
                    stem_status[k] = 'TODO'
            n_reset = sum(1 for v in stem_status.values() if v == 'TODO')
            print(f"{_ts()} --retry: reset {len(RETRY_RESET_STATES)} state types → {n_reset} TODO")
    else:
        stem_status = {}

    # Build stem list from source dirs
    all_sources = convert_project.scan_sources(cfg['source_dirs'])
    stem_to_subdir = convert_project.build_stem_map(all_sources, cfg['source_dirs'])
    for src in all_sources:
        key = f"{stem_to_subdir[src.stem]}/{src.name}"
        if key not in stem_status:
            stem_status[key] = 'TODO'

    def _save():
        state = {'stem_status': stem_status, 'updated': time.strftime('%Y-%m-%d %H:%M:%S')}
        state_path.write_text(json.dumps(state, indent=2))

    log_dir.mkdir(parents=True, exist_ok=True)
    MAX_COPILOT_ATTEMPTS = 20
    copilot_attempts: dict[str, int] = {}

    # Per-strategy defaults
    incr = strategy in ('overwrite', 'baseline')  # incremental unless clean
    use_latest = (strategy == 'baseline')

    print(f"{_ts()} Siege mode — {len(stem_status)} stems, strategy={strategy}")
    print(f"{_ts()} curr={build_curr}" + (f", latest={build_latest}" if use_latest else ""))

    # ── Auto-generate cpp_candidates if missing (full f2c pipeline) ──
    if not cpp_candidates.exists():
        print(f"{_ts()} cpp_candidates/ not found — running full f2c pipeline ...")
        all_srcs = convert_project.scan_sources(cfg['source_dirs'])
        stem_map = convert_project.build_stem_map(all_srcs, cfg['source_dirs'])
        pipeline_log = convert_project.run_pipeline(all_srcs, cpp_candidates, cfg, timeout=1800)
        convert_project.organize_pipeline_output(cpp_candidates, stem_map)

    # ── Main loop ──
    _first_run = True
    while True:
        has_wip = any(v == 'WIP' for v in stem_status.values())

        # ── Baseline iteration ──────────────────────────────────
        # No WIP → build+benchmark current state first, then advance TODO → WIP.
        if not has_wip:
            pass_wip = {s for s, st in stem_status.items() if st in ('PASS', 'WIP')}
            n_cpp = len(pass_wip)
            n_f = len(stem_status) - n_cpp

            print(f"  {'─' * 56}")
            print(f"  [{_color_status('baseline')}] Baseline verification ({n_cpp} cpp, {n_f} f)")

            # Setup build dir
            if strategy == 'clean':
                if build_curr.exists():
                    shutil.rmtree(build_curr)
            elif use_latest and build_latest.exists() and not build_curr.exists():
                print(f"    copying {build_latest.name} → {build_curr.name} ...")
                shutil.copytree(str(build_latest), str(build_curr), symlinks=True)

            build_curr.mkdir(parents=True, exist_ok=True)
            build_nastran95._setup_build_dir(build_curr, cpp_candidates_dir=cpp_candidates)
            # Ensure log dir exists (may have been wiped by clean strategy)
            log_dir.mkdir(parents=True, exist_ok=True)

            use_fort = (n_cpp == 0)
            if use_fort:
                _reset_step_ts()
                build_nastran95.reset_step_ts()
                b_start = time.monotonic()
                ok = build_nastran95._build_fort(build_curr, jobs, fflags, clean=False)
                build_output = 'pure Fortran build'
                build_ok = ok
                bench_elapsed = 0.0
                fail_details = ''
                if not ok:
                    build_ok = False
                else:
                    cmd = [
                        sys.executable, str(BENCHMARK_SCRIPT),
                        '--build-dir', str(build_curr), '--timeout', '10', '--max-test-time', '30',
                    ]
                    bench_start = time.monotonic()
                    try:
                        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, cwd=PROJECT_ROOT)
                        bench_output = proc.stdout + '\n' + proc.stderr
                    except subprocess.TimeoutExpired as exc:
                        raw = getattr(exc, 'stdout', b'')
                        if isinstance(raw, bytes):
                            raw = raw.decode('utf-8', errors='replace')
                        bench_output = raw or ''
                        build_ok = False
                        fail_details = 'TIMEOUT: benchmark suite total time exceeded 60s'
                    else:
                        bench_elapsed = time.monotonic() - bench_start
                        build_output = bench_output
                        passed = False
                        fail_lines = [l.strip() for l in bench_output.splitlines()
                                      if l.strip().startswith(('TIMEOUT', 'SLOW', 'CRASHED', 'DIFF'))]
                        fail_details = '; '.join(fail_lines) if fail_lines else ''
                        for line in bench_output.splitlines():
                            s = line.strip()
                            if s.startswith('FAIL:') or s.startswith('FAIL '):
                                try:
                                    passed = int(s.split()[1]) == 0
                                except (IndexError, ValueError):
                                    pass
                                break
                        if not fail_lines:
                            passed = (proc.returncode == 0)
                        if not passed and not fail_details:
                            fail_details = 'DIFF (unknown)'
                        build_ok = passed
                b_elapsed = time.monotonic() - b_start
            else:
                _reset_step_ts()
                build_nastran95.reset_step_ts()
                b_start = time.monotonic()
                build_ok, build_output, fail_details, bench_elapsed = _build_and_benchmark(
                    stem_status, cfg, build_curr, cpp_candidates,
                    fflags, cxxflags, jobs, incremental=incr)
                b_elapsed = time.monotonic() - b_start

            # Log — baseline.log
            log_path = log_dir / 'baseline.log'
            log_path.write_text(build_output)

            # Parse & print
            bc = _parse_bench_counts(build_output)
            if 'TIMEOUT' in fail_details:
                bench_tag = f"TIMEOUT({bc['timeout']})" if bc['timeout'] else 'TIMEOUT'
            else:
                bench_tag = f"PASS({bc['p']})" if build_ok and not fail_details else \
                             f"CRASH({bc['crash']})" if bc['crash'] else \
                             f"DIFF({bc['diff']})" if bc['diff'] else \
                             f"TIMEOUT({bc['timeout']})" if bc['timeout'] else "?"

            if not build_ok:
                print(f"{_ts()} build {_color_status('BUILD_FAIL')}  log: {log_path}")
                break
            elif fail_details:
                first = fail_details.split(';')[0].strip()
                status_tag = first.split()[0].rstrip(':') if first else 'DIFF'
                build_time = b_elapsed - bench_elapsed
                print(f"{_ts(build_time)} {_C['green']}build OK{_C['reset']}  log: {log_path}")
                bc = _bench_color(bench_tag)
                print(f"{_ts(bench_elapsed)} {bc}benchmark{_C['reset']} {_color_bench_tag(bench_tag)}  diff: {build_curr / 'results'}/")
                break
            else:
                build_time = b_elapsed - bench_elapsed
                bc = _bench_color(bench_tag)
                print(f"{_ts(build_time)} {_C['green']}build OK{_C['reset']}  log: {log_path}")
                print(f"{_ts(bench_elapsed)} {bc}benchmark{_C['reset']} {_color_bench_tag(bench_tag)}")

                # Baseline PASS → advance first TODO to WIP
                for k in stem_status:
                    if stem_status[k] == 'TODO':
                        stem_status[k] = 'WIP'
                        _save()
                        break
                continue

        # ── Normal WIP iteration ───────────────────────────────
        next_key = _strategy_next_key(stem_status)
        if not next_key:
            break

        subdir, fname = next_key.split('/', 1)
        next_stem = Path(fname).stem
        old_status = stem_status[next_key]

        if old_status == 'TODO':
            stem_status[next_key] = 'WIP'
            copilot_attempts[next_key] = 0
            _save()

        pass_wip = {s for s, st in stem_status.items() if st in ('PASS', 'WIP')}
        n_pass = sum(1 for st in stem_status.values() if st == 'PASS')
        n_cpp = len(pass_wip)
        n_f = len(stem_status) - n_cpp

        print(f"  {'─' * 56}")
        print(f"  [{_color_status(stem_status[next_key])}] {next_key} ({n_cpp} cpp, {n_f} f)")

        # Setup build dir per strategy
        if strategy == 'clean':
            if build_curr.exists():
                shutil.rmtree(build_curr)
        elif use_latest and build_latest.exists() and not build_curr.exists():
            print(f"    copying {build_latest.name} → {build_curr.name} ...")
            shutil.copytree(str(build_latest), str(build_curr), symlinks=True)

        build_curr.mkdir(parents=True, exist_ok=True)
        build_nastran95._setup_build_dir(build_curr, cpp_candidates_dir=cpp_candidates)

        # Build + benchmark — use pure Fortran for baseline (0 cpp)
        use_fort = (n_cpp == 0)
        if use_fort:
            _reset_step_ts()
            build_nastran95.reset_step_ts()
            b_start = time.monotonic()
            ok = build_nastran95._build_fort(build_curr, jobs, fflags, clean=False)
            build_output = 'pure Fortran build'
            build_ok = ok
            bench_elapsed = 0.0
            fail_details = ''
            if not ok:
                build_ok = False
            else:
                # Benchmark
                cmd = [
                    sys.executable, str(BENCHMARK_SCRIPT),
                    '--build-dir', str(build_curr), '--timeout', '10', '--max-test-time', '30',
                ]
                bench_start = time.monotonic()
                try:
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, cwd=PROJECT_ROOT)
                    bench_output = proc.stdout + '\n' + proc.stderr
                except subprocess.TimeoutExpired as exc:
                    raw = getattr(exc, 'stdout', b'')
                    if isinstance(raw, bytes):
                        raw = raw.decode('utf-8', errors='replace')
                    bench_output = raw or ''
                    build_ok = False
                    fail_details = 'TIMEOUT: benchmark suite total time exceeded 60s'
                else:
                    bench_elapsed = time.monotonic() - bench_start
                    build_output = bench_output
                    passed = False
                    fail_lines = [l.strip() for l in bench_output.splitlines()
                                  if l.strip().startswith(('TIMEOUT', 'SLOW', 'CRASHED', 'DIFF'))]
                    fail_details = '; '.join(fail_lines) if fail_lines else ''
                    for line in bench_output.splitlines():
                        s = line.strip()
                        if s.startswith('FAIL:') or s.startswith('FAIL '):
                            try:
                                passed = int(s.split()[1]) == 0
                            except (IndexError, ValueError):
                                pass
                            break
                    if not fail_lines:
                        passed = (proc.returncode == 0)
                    if not passed and not fail_details:
                        fail_details = 'DIFF (unknown)'
                    build_ok = passed
            b_elapsed = time.monotonic() - b_start
        else:
            _reset_step_ts()
            build_nastran95.reset_step_ts()
            b_start = time.monotonic()
            build_ok, build_output, fail_details, bench_elapsed = _build_and_benchmark(
                stem_status, cfg, build_curr, cpp_candidates,
                fflags, cxxflags, jobs, incremental=incr)
            b_elapsed = time.monotonic() - b_start

        sub_log_dir = log_dir / subdir
        sub_log_dir.mkdir(parents=True, exist_ok=True)
        # Baseline run (no WIP/PASS): write top-level baseline.log
        if n_cpp == 0:
            log_path = log_dir / 'baseline.log'
        else:
            log_path = sub_log_dir / f'{next_stem}.log'
        log_path.write_text(build_output)

        # Parse benchmark counts from output
        bc = _parse_bench_counts(build_output)
        if 'TIMEOUT' in fail_details:
            bench_tag = f"TIMEOUT({bc['timeout']})" if bc['timeout'] else 'TIMEOUT'
        else:
            bench_tag = f"PASS({bc['p']})" if build_ok and not fail_details else \
                         f"CRASH({bc['crash']})" if bc['crash'] else \
                         f"DIFF({bc['diff']})" if bc['diff'] else \
                         f"TIMEOUT({bc['timeout']})" if bc['timeout'] else "?"

        if not build_ok:
            status = 'BUILD_FAIL'
            print(f"{_ts()} build {_color_status(status)}  log: {log_path}")
        elif fail_details:
            first = fail_details.split(';')[0].strip()
            status = first.split()[0].rstrip(':') if first else 'DIFF'
            build_time = b_elapsed - bench_elapsed
            bc = _bench_color(bench_tag)
            print(f"{_ts(build_time)} {_C['green']}build OK{_C['reset']}  log: {log_path}")
            print(f"{_ts(bench_elapsed)} {bc}benchmark{_C['reset']} {_color_bench_tag(bench_tag)}  diff: {build_curr / 'results'}/")
        else:
            status = 'PASS'
            build_time = b_elapsed - bench_elapsed
            bc = _bench_color(bench_tag)
            print(f"{_ts(build_time)} {_C['green']}build OK{_C['reset']}  log: {log_path}")
            print(f"{_ts(bench_elapsed)} {bc}benchmark{_C['reset']} {_color_bench_tag(bench_tag)}")

        # ── Statistics line ──
        # Recompute after this iteration's result
        _n_pass = n_pass + (1 if status == 'PASS' else 0)
        _n_bf = sum(1 for v in stem_status.values() if v == 'BUILD_FAIL') + (1 if status == 'BUILD_FAIL' else 0)
        _n_be = sum(1 for v in stem_status.values()
                    if v in ('DIFF', 'TIMEOUT', 'SLOW', 'CRASHED'))
        if status in ('DIFF', 'TIMEOUT', 'SLOW', 'CRASHED'):
            _n_be += 1
        total = _n_pass + _n_bf + _n_be
        # Use the next stem's key for the stats display
        pp = _n_pass * 100.0 / total if total else 0
        bp = _n_bf * 100.0 / total if total else 0
        ep = _n_be * 100.0 / total if total else 0
        print(f"    [{_C['green']}{_n_pass}({pp:.1f}%){_C['reset']} | "
              f"{_C['red']}{_n_bf}({bp:.1f}%){_C['reset']} | "
              f"{_C['yellow']}{_n_be}({ep:.1f}%){_C['reset']}]")

        # ── PASS ──
        if status == 'PASS':
            stem_status[next_key] = 'PASS'
            # Mark next TODO as WIP (if any)
            for k in stem_status:
                    if stem_status[k] == 'TODO':
                        stem_status[k] = 'WIP'
                        break
            _save()
            if use_latest:
                if build_latest.exists():
                    shutil.rmtree(build_latest)
                shutil.copytree(str(build_curr), str(build_latest), symlinks=True)
                print(f"    copied curr → latest")
            continue

        # ── FAIL ──
        stem_status[next_key] = status
        build_nastran95._clean_cpp_h(build_curr)
        # Remove stale .o so next build recompiles from .f (fallback)
        stale_o = build_curr / subdir / f'{next_stem}.o'
        stale_o.unlink(missing_ok=True)
        _save()

        # Copilot retry
        if copilot:
            n_attempts = copilot_attempts.get(next_key, 0)
            if n_attempts < MAX_COPILOT_ATTEMPTS:
                copilot_attempts[next_key] = n_attempts + 1
                py_before = _snapshot_py_files()
                rc = _run_copilot(next_stem, subdir, status, build_curr)
                if rc == 0:
                    py_after = _snapshot_py_files()
                    if py_after != py_before:
                        if cpp_candidates.exists():
                            shutil.rmtree(cpp_candidates)
                        pass_wip2 = {s for s, st in stem_status.items()
                                     if st in ('PASS', 'WIP')}
                        _reconvert_all(pass_wip2, cpp_candidates, build_curr, cfg)
                        f2, c2 = build_nastran95._get_flags(mode)
                        build_nastran95._regenerate_makefiles(build_curr, pass_wip2, f2, c2)
                    continue

            print(f"    copilot gave up — {next_key} stays {_color_status(status)}")

        # Advance to next TODO even on failure
        for k in stem_status:
            if stem_status[k] == 'TODO':
                stem_status[k] = 'WIP'
                _save()
                break

        if not keep_going:
            # Only one WIP iteration per run, exit after one attempt
            break

    # ── Final summary ──
    n_pass = sum(1 for v in stem_status.values() if v == 'PASS')
    n_fail = sum(1 for v in stem_status.values() if v in FAIL_TYPES)
    print(f"\n{_ts()} Siege complete: {_color_status('PASS')} {n_pass}, "
          f"{n_fail} FAIL, {len(stem_status)} total")
    if build_latest.exists():
        print(f"{_ts()} Latest: {build_latest}")


# ═══════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════

def main() -> None:
    parser = argparse.ArgumentParser(
        description='f2c-workaholic — Multi-Action Fortran→C++ Pipeline')
    parser.add_argument('--config', '-c', required=True,
                        help='Path to project JSON config (e.g. f2c_nastran95.json)')
    parser.add_argument('--action', '-a', choices=['f2c', 'siege'], nargs='+',
                        default=['siege'],
                        help='Pipeline actions (can combine: -a f2c siege)')

    # f2c flags
    parser.add_argument('--reset', action='store_true',
                        help='[f2c] Reset all stems to TODO (fresh f2c_state.json)')
    parser.add_argument('--force', '-f', action='store_true',
                        help='[f2c] Force re-run pipeline')
    parser.add_argument('--target', '-t', action='append', default=[],
                        help='[f2c] Specific subdir/stem to convert (repeatable)')
    parser.add_argument('--timeout', type=int, default=1800,
                        help='[f2c] Pipeline timeout in seconds')

    # siege flags
    parser.add_argument('--resume', '-r', action='store_true',
                        help='[siege] Resume from saved state')
    parser.add_argument('--retry', action='store_true',
                        help='[siege] Resume + reset non-PASS to TODO. Implies --resume.')
    parser.add_argument('-k', '--keep-going', action='store_true',
                        help='[siege] Continue after failures')
    parser.add_argument('--copilot', action='store_true',
                        help='[siege] Auto-fix failures via copilot')
    parser.add_argument('--no-fallback', action='store_true',
                        help='[siege] Keep .cpp on failure (don\'t revert)')
    parser.add_argument('--incremental', '-i', action='store_true',
                        help='[siege] Incremental build (preserve .o files)')
    parser.add_argument('--strategy', choices=['clean', 'overwrite', 'baseline'],
                        default='overwrite',
                        help='[siege] Build strategy: clean (delete curr, full rebuild), '
                             'overwrite (keep curr, delete WIP .o only, no latest), '
                             'baseline (copy curr→latest on PASS, keep .o)')

    # shared
    parser.add_argument('--jobs', '-j', type=int, default=cpu_count(),
                        help=f'Parallel jobs (default: {cpu_count()})')
    parser.add_argument('--mode', '-m', choices=['debug', 'release'], default='debug',
                        help='Build mode')
    args = parser.parse_args()

    cfg = load_config(Path(args.config))
    target_dir = cfg['target_dir']
    print(f"{_ts()} Config: {Path(args.config).name}")
    print(f"{_ts()} Target: {target_dir}")
    print(f"{_ts()} Actions: {', '.join(args.action)}")

    for act in args.action:
        if act == 'f2c':
            action_f2c(cfg, reset=args.reset,
                       force=args.force,
                       targets=args.target or None,
                       timeout=args.timeout)
        elif act == 'siege':
            if args.retry:
                args.resume = True
            action_siege(cfg, jobs=args.jobs, mode=args.mode,
                         resume=args.resume, retry=args.retry,
                         keep_going=args.keep_going,
                         copilot=args.copilot,
                         no_fallback=args.no_fallback,
                         incremental=args.incremental,
                         strategy=args.strategy)


if __name__ == '__main__':
    main()
