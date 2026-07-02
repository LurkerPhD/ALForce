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
def _ts() -> str:
    return f"[{time.strftime('%H:%M:%S')} +{time.monotonic() - _START_TS:.1f}s]"


def _reset_ts() -> None:
    global _START_TS
    _START_TS = time.monotonic()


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


def _build_and_benchmark(stem_status: dict[str, str], cfg: dict,
                         build_dir: Path, cpp_candidates: Path,
                         fflags: str, cxxflags: str, jobs: int,
                         incremental: bool = False) -> tuple[bool, str, str, float]:
    """Build + benchmark. Returns (ok, output, fail_details, bench_elapsed).

    *stem_status* is the FULL state dict — PASS+WIP use .cpp, everything else uses .f.
    """
    state = {'stem_status': stem_status}

    ok, build_output = build_nastran95._build_mixed(
        build_dir, state, jobs, fflags, cxxflags, clean=False, incremental=incremental)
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
        bench_output = getattr(exc, 'stdout', '') or ''
        return (False, build_output + '\n' + bench_output,
                'TIMEOUT: benchmark suite total time exceeded 60s', 0.0)

    bench_elapsed = time.monotonic() - bench_start
    build_output += '\n' + bench_output

    passed = False
    fail_lines = [l.strip() for l in bench_output.splitlines()
                  if l.strip().startswith(('TIMEOUT', 'SLOW', 'CRASHED', 'FAIL'))]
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
        fail_details = 'BENCHMARK_FAIL (unknown)'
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
    # 'BENCHMARK_FAIL',
)


# ── Strategies ────────────────────────────────────────────────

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
                 no_fallback: bool = False, incremental: bool = False) -> None:
    """1-by-1 incremental replacement loop."""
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

    print(f"{_ts()} Siege mode — {len(stem_status)} stems, strategy=next")
    print(f"{_ts()} curr={build_curr}, latest={build_latest}")

    # ── Main loop ──
    while True:
        next_key = _strategy_next_key(stem_status)
        if not next_key:
            n_pass = sum(1 for v in stem_status.values() if v == 'PASS')
            print(f"{_ts()} All tasks complete — {n_pass} PASS")
            break

        subdir, fname = next_key.split('/', 1)
        next_stem = Path(fname).stem

        if stem_status[next_key] == 'TODO':
            stem_status[next_key] = 'WIP'
            copilot_attempts[next_key] = 0
            _save()
            print(f"  {'─' * 40}")
            print(f"  {_C['cyan']}[WIP]{_C['reset']} {next_key}")

        pass_wip = {s for s, st in stem_status.items() if st in ('PASS', 'WIP')}
        n_pass = sum(1 for st in stem_status.values() if st == 'PASS')

        # Setup build dir from latest if available, else fresh
        if incremental and build_latest.exists() and not build_curr.exists():
            print(f"    copying {build_latest.name} → {build_curr.name} ...")
            shutil.copytree(str(build_latest), str(build_curr), symlinks=True)

        build_curr.mkdir(parents=True, exist_ok=True)
        build_nastran95._setup_build_dir(build_curr)

        # Build + benchmark
        print(f"    building ({len(pass_wip)} cpp, {len(stem_status) - len(pass_wip)} f) ...",
              end=' ', flush=True)
        b_start = time.monotonic()
        build_ok, build_output, fail_details, bench_elapsed = _build_and_benchmark(
            stem_status, cfg, build_curr, cpp_candidates,
            fflags, cxxflags, jobs, incremental=incremental)
        b_elapsed = time.monotonic() - b_start

        sub_log_dir = log_dir / subdir
        sub_log_dir.mkdir(parents=True, exist_ok=True)
        (sub_log_dir / f'{next_stem}.log').write_text(build_output)

        FAIL_TYPES = ('BUILD_FAIL', 'TIMEOUT', 'SLOW', 'CRASHED', 'BENCHMARK_FAIL', 'F2C_FAIL')
        n_fail = sum(1 for v in stem_status.values() if v in FAIL_TYPES)
        n_bfail = sum(1 for v in stem_status.values() if v == 'BUILD_FAIL')

        if not build_ok:
            print(f"{_C['red']}BUILD FAIL{_C['reset']} ({b_elapsed:.1f}s)")
            status = 'BUILD_FAIL'
        elif fail_details:
            first = fail_details.split(';')[0].strip()
            status = first.split()[0] if first else 'BENCHMARK_FAIL'
            print(f"{_C['yellow']}{status}{_C['reset']} ({b_elapsed:.1f}s, bench={bench_elapsed:.1f}s)")
        else:
            print(f"{_C['green']}PASS{_C['reset']} ({b_elapsed:.1f}s, bench={bench_elapsed:.1f}s)")
            status = 'PASS'

        # ── PASS ──
        if status == 'PASS':
            stem_status[next_key] = 'PASS'
            _save()
            # Promote curr → latest
            if build_latest.exists():
                shutil.rmtree(build_latest)
            build_curr.rename(build_latest)
            print(f"    {_C['green']}promoted{_C['reset']} curr → latest "
                  f"({n_pass + 1} PASS / {len(stem_status)} total)")
            continue

        # ── FAIL ──
        stem_status[next_key] = status
        build_nastran95._clean_cpp_h(build_curr)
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
                    continue  # retry same WIP

            print(f"    copilot gave up — {next_key} stays {status}")

        if not keep_going:
            break

    # ── Final summary ──
    n_pass = sum(1 for v in stem_status.values() if v == 'PASS')
    n_fail = sum(1 for v in stem_status.values() if v in FAIL_TYPES)
    print(f"\n{_ts()} Siege complete: {n_pass} PASS, {n_fail} FAIL, {len(stem_status)} total")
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
                         incremental=args.incremental)


if __name__ == '__main__':
    main()
