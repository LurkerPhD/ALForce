#!/usr/bin/env python3
"""
f2c-edd-loop — Incremental Fortran→C++ Replacement Engine
============================================================

Usage:
    pypy3 edd_loop.py -c cfg.json                     # default edd loop
    pypy3 edd_loop.py -c cfg.json --reset              # all stems → TODO
    pypy3 edd_loop.py -c cfg.json --fresh              # wipe target first
    pypy3 edd_loop.py -c cfg.json --fix                # auto-fix failures
    pypy3 edd_loop.py -c cfg.json --advance 5          # process 5 stems only
"""

from __future__ import annotations

import sys
import shutil
import subprocess
import argparse
import json
from typing import Optional
import os
import signal
import time
from pathlib import Path
from os import cpu_count


# ── Canonical state names ─────────────────────────────────────
STATE_PASS      = 'PASS'
STATE_WIP       = 'WIP'
STATE_TODO      = 'TODO'
STATE_BUILD     = 'BUILD_FAIL'
STATE_DIFF      = 'DIFF'       # benchmark numerical mismatch
STATE_TIMEOUT   = 'TIMEOUT'
STATE_SLOW      = 'SLOW'
STATE_CRASHED   = 'CRASHED'
STATE_F2C_FAIL  = 'F2C_FAIL'
_RUNTIME_FAILS = (STATE_DIFF, STATE_TIMEOUT, STATE_SLOW, STATE_CRASHED)
_ALL_FAILS     = (STATE_BUILD, STATE_DIFF, STATE_TIMEOUT, STATE_SLOW, STATE_CRASHED, STATE_F2C_FAIL)

# ── Retry-configurable states ─────────────────────────────────
# When --retry is used, these states are reset back to TODO.
# Overridable via config.json "edd.retry_reset_states".
RETRY_RESET_STATES_DEFAULT = (
    STATE_WIP,
    STATE_BUILD,
    STATE_CRASHED,
    STATE_DIFF,
    STATE_SLOW,
    STATE_TIMEOUT,
)

# ── Fix-trigger states ─────────────────────────────────────────
# When --fix is active, only these failure types trigger auto-fix.
# Overridable via config.json "edd.fix_trigger_states".
FIX_TRIGGER_STATES_DEFAULT = (
    STATE_BUILD,
    STATE_CRASHED,
    STATE_DIFF,
    STATE_SLOW,
    STATE_TIMEOUT,
)

# ── Fix loop limits ────────────────────────────────────────────
# Overridable via config.json "edd.max_fix_attempts" / "edd.max_verify_retries".
MAX_FIX_ATTEMPTS_DEFAULT = 2
MAX_VERIFY_RETRIES_DEFAULT = 3  # Phase 2 retries within one fix attempt

# Effective values — populated from config.json's "edd" section by
# _load_edd_tuning(); the module defaults apply when keys are absent.
RETRY_RESET_STATES = RETRY_RESET_STATES_DEFAULT
FIX_TRIGGER_STATES = FIX_TRIGGER_STATES_DEFAULT
MAX_FIX_ATTEMPTS = MAX_FIX_ATTEMPTS_DEFAULT
MAX_VERIFY_RETRIES = MAX_VERIFY_RETRIES_DEFAULT


# ── Status colors ──────────────────────────────────────────────
_C = {
    'green': '\033[32m', 'red': '\033[31m', 'yellow': '\033[33m',
    'blue': '\033[34m', 'magenta': '\033[35m',
    'cyan': '\033[36m', 'bold': '\033[1m', 'reset': '\033[0m',
}
_STATUS_COLOR = {
    STATE_PASS: _C['green'],
    STATE_WIP: _C['cyan'],
    STATE_TODO: '',
    STATE_BUILD: _C['red'],
    STATE_DIFF: _C['yellow'],
    STATE_TIMEOUT: _C['yellow'],
    STATE_SLOW: _C['yellow'],
    STATE_CRASHED: _C['magenta'],
    STATE_F2C_FAIL: _C['blue'],
    'baseline': _C['cyan'],
}
FAIL_TYPES = tuple(k for k in _STATUS_COLOR if k not in (STATE_PASS, STATE_WIP, STATE_TODO))



# ── Tee: duplicate stdout/stderr to a log file ────────────────
class _Tee:
    """Duplicate writes to both the original stream and a log file."""
    def __init__(self, stream, log_file):
        self.stream = stream
        self.log_file = log_file
    def write(self, text):
        self.stream.write(text)
        self.log_file.write(text)
        self.log_file.flush()
    def flush(self):
        self.stream.flush()
        self.log_file.flush()

def _install_tee(log_path: Path) -> tuple:
    """Replace sys.stdout/sys.stderr with Tee that writes to *log_path*.
    Returns (old_stdout, old_stderr) for restoration."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    lf = log_path.open('w', encoding='utf-8', buffering=1)
    old_out = sys.stdout
    old_err = sys.stderr
    sys.stdout = _Tee(sys.stdout, lf)
    sys.stderr = _Tee(sys.stderr, lf)
    return old_out, old_err


# ── Timestamp / elapsed tracking ──────────────────────────────
_START_TS = time.monotonic()
_STEP_TS = time.monotonic()


def _ts(step_override: float | None = None) -> str:
    """Return combined timestamp + elapsed: ``[HH:MM:SS +step(total)]``."""
    now = time.monotonic()
    step = step_override if step_override is not None else (now - _STEP_TS)
    total = now - _START_TS
    return f"[{time.strftime('%H:%M:%S')} +{step:.1f}({total:.1f})]"


def _reset_ts() -> None:
    global _START_TS, _STEP_TS
    now = time.monotonic()
    _START_TS = now
    _STEP_TS = now


def _reset_step_ts() -> None:
    global _STEP_TS
    _STEP_TS = time.monotonic()


# ── Helper: write log with timestamp header ──────────────────
def _write_log(path: Path, content: str) -> None:
    """Write *content* to *path*, prefixed with a timestamp header."""
    ts = time.strftime('%Y-%m-%d %H:%M:%S')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# Log created: {ts}\n{content}")

# ── Import skill modules ──────────────────────────────────────
_SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = _SCRIPT_DIR.parent
_SKILLS = PROJECT_ROOT / '.github' / 'skills'
_CONVERT_DIR = _SKILLS / 'convert' / 'scripts'
for d in (_CONVERT_DIR,):
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))
import convert_project
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / 'scripts'))
if str(PROJECT_ROOT / 'scripts' / 'util') not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / 'scripts' / 'util'))
from agent_runner import load_agent_config, list_agent_names, run_agent
from git_utils import (
    git_config_user_name, git_status, git_dirty, git_checkout,
    git_commit, snapshot_mtimes, newest_mtime, oldest_mtime,
)

RUN_PIPELINE = PROJECT_ROOT / 'scripts' / 'run_pipeline.py'

STATE_FILE = 'f2c_state.json'

# Virtual stem key used to attribute a baseline failure to no concrete stem:
# the fix flow agent is told to analyze the build/benchmark log directly and
# name gap tests after whatever stem it finds (or gap_baseline).  Never
# stored in f2c_state.json — filtered on load, popped after the fix flow.
_BASELINE_KEY = 'baseline/baseline'


def _resolve_script(path_str: str, cfg: dict) -> Path:
    """Resolve a script path from config (relative to config dir)."""
    p = Path(path_str)
    if p.is_absolute():
        return p
    return cfg.get('_config_dir', PROJECT_ROOT) / p


def _run_setup_if_needed(cfg: dict) -> None:
    """Run setup_script if any source_dir is missing."""
    script = cfg.get('setup_script')
    if not script:
        return
    source_dirs = cfg.get('source_dirs', [])
    all_ok = True
    for sd in source_dirs:
        d = Path(sd)
        if not d.exists() or not any(d.iterdir()):
            all_ok = False
            break
    if all_ok:
        return

    script_path = _resolve_script(script, cfg)
    if not script_path.exists():
        print(f"{_ts()} {_C['yellow']}WARNING:{_C['reset']} setup_script not found: {script_path}")
        return

    print(f"{_ts()} 运行 setup_script: {script_path.name} ...")
    import subprocess
    result = subprocess.run(
        [sys.executable, str(script_path)],
        cwd=PROJECT_ROOT, capture_output=True, text=True)
    if result.stdout:
        for line in result.stdout.splitlines():
            print(f"  {line}")
    if result.returncode != 0:
        print(f"{_ts()} {_C['red']}ERROR:{_C['reset']} setup_script 失败")
        if result.stderr:
            print(f"  {result.stderr[:500]}")
        sys.exit(1)
    print(f"{_ts()} {_C['green']}setup OK{_C['reset']}")


def _import_build_script(cfg: dict):
    """Import the build script module from cfg['build_script'].

    The module must export:
      - BINARY_NAME          (str, e.g. 'nastran' or 'mystran')
      - _get_flags(mode)     → (fflags, cxxflags)
      - _setup_build_dir(build_dir, cpp_candidates_dir)
      - _build_fort(build_dir, jobs, fflags, clean) → (ok, output)
      - _build_mixed(build_dir, f2c_state, jobs, fflags, cxxflags,
                     clean, incremental, cpp_candidates_dir) → (ok, output)
      - _regenerate_makefiles(build_dir, converted, fflags, cxxflags)
    """
    script = cfg.get('build_script')
    if not script:
        print(f"{_ts()} {_C['red']}ERROR:{_C['reset']} config must specify 'build_script'",
              file=sys.stderr)
        sys.exit(1)
    script_path = _resolve_script(script, cfg)
    sys.path.insert(0, str(script_path.parent))
    mod_name = script_path.stem
    import importlib
    mod = importlib.import_module(mod_name)
    if not hasattr(mod, 'BINARY_NAME'):
        mod.BINARY_NAME = 'nastran'
    return mod


def _benchmark_script(cfg: dict) -> Path:
    """Return the benchmark script path from config."""
    script = cfg.get('benchmark_script')
    if not script:
        print(f"{_ts()} {_C['red']}ERROR:{_C['reset']} config must specify 'benchmark_script'",
              file=sys.stderr)
        sys.exit(1)
    return _resolve_script(script, cfg)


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


def _load_edd_tuning() -> None:
    """Load EDD tuning values from config.json's ``edd`` section.

    Falls back to the module defaults for any missing or invalid key.
    """
    global RETRY_RESET_STATES, FIX_TRIGGER_STATES, MAX_FIX_ATTEMPTS, MAX_VERIFY_RETRIES
    try:
        root_cfg = json.loads((PROJECT_ROOT / 'config.json').read_text())
    except (OSError, json.JSONDecodeError):
        return
    tuning = root_cfg.get('edd')
    if not isinstance(tuning, dict):
        return
    retry = tuning.get('retry_reset_states')
    if isinstance(retry, (list, tuple)) and retry:
        RETRY_RESET_STATES = tuple(retry)
    fix = tuning.get('fix_trigger_states')
    if isinstance(fix, (list, tuple)) and fix:
        FIX_TRIGGER_STATES = tuple(fix)
    max_fa = tuning.get('max_fix_attempts')
    if isinstance(max_fa, int) and not isinstance(max_fa, bool) and max_fa > 0:
        MAX_FIX_ATTEMPTS = max_fa
    max_vr = tuning.get('max_verify_retries')
    if isinstance(max_vr, int) and not isinstance(max_vr, bool) and max_vr > 0:
        MAX_VERIFY_RETRIES = max_vr


# ═══════════════════════════════════════════════════════════════
# Action: f2c — scan + convert
# ═══════════════════════════════════════════════════════════════

def action_f2c(cfg: dict, reset: bool = False,
               force: bool = False, targets: list[str] | None = None,
               timeout: int = 1800,
               explicit: bool = False) -> None:
    """Scan sources, generate f2c_state.json, run pipeline.

    When *explicit* is True (user passed ``-a f2c``), the pipeline always
    runs, ignoring the ``_pipeline_done`` sentinel.
    """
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
        print(f"{_ts()} Reading {state_path}")
        existing = json.loads(state_path.read_text())
        n_pass = sum(1 for v in existing.get('stem_status', {}).values() if v == STATE_PASS)
        n_wip  = sum(1 for v in existing.get('stem_status', {}).values() if v == STATE_WIP)
        print(f"{_ts()} Merging with existing state ({n_pass} PASS, {n_wip} WIP)")

    state = convert_project.generate_state(all_sources, stem_to_subdir, existing)
    n_todo = sum(1 for v in state['stem_status'].values() if v == STATE_TODO)
    n_pass = sum(1 for v in state['stem_status'].values() if v == STATE_PASS)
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

    # Sentinel (skip only when not explicit and not forced)
    done_sentinel = cpp_candidates / '_pipeline_done'
    if not explicit and not force and done_sentinel.exists():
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
        print(f"{_ts()} Reading {state_path}")
        state = json.loads(state_path.read_text())
        modified = False
        for stem in pipeline_failed:
            for key in list(state.get('stem_status', {}).keys()):
                if Path(key).stem == stem and state['stem_status'][key] not in (STATE_PASS, STATE_F2C_FAIL):
                    state['stem_status'][key] = STATE_F2C_FAIL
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
# Action: prod — 1-by-1 incremental replacement
# ═══════════════════════════════════════════════════════════════

def _is_gap_test_path(rel: str, gap_prefix: str) -> bool:
    """True if a tests/-relative path belongs to a gap test for *gap_prefix*.

    Gap tests may live in tests/unit/test_*.py, tests/e2e_single/,
    tests/convert_only/, tests/e2e_multi/<name>/, or legacy tests/<name>.f
    per the extract-f2c-gap format ladder.
    """
    p = Path(rel)
    if p.parent.name.startswith(gap_prefix):
        return True  # multi-file dir: .../gap_ais/CMakeLists.txt, .../gap_ais/a.f
    if not p.suffix and p.name.startswith(gap_prefix) and (PROJECT_ROOT / rel).is_dir():
        return True  # bare directory entry for a multi-file test: .../gap_ais/
    if p.suffix.lower() in {'.f', '.f90', '.F', '.F90', '.for', '.f77'}:
        return p.stem.startswith(gap_prefix)
    if p.suffix.lower() == '.py':
        # unit test: tests/unit/test_gap_<stem>*.py (strip the test_ prefix)
        stem = p.stem[5:] if p.stem.startswith('test_') else p.stem
        return stem.startswith(gap_prefix)
    return False


def _classify_gap_test_path(rel: str, gap_prefix: str):
    """Classify a changed tests/-relative path into its test format.

    Returns ``(format, test_name, commit_path)`` or ``(None, None, None)``.
    The four formats are handled separately because they live in different
    directories and need different verification/commit treatment:

      format        location                        verification style
      -----------   -----------------------------   ------------------
      unit          tests/unit/test_gap_<stem>.py   pytest <file> must FAIL
      convert_only  tests/convert_only/<name>.f     run.py FAIL (no Fortran exe)
      e2e_single    tests/e2e_single/<name>.f       run.py FAIL + Fortran binary
      e2e_multi     tests/e2e_multi/<name>/…        run.py FAIL + Fortran binary
                                                    + CMakeLists/f2c_convert.txt
    """
    p = Path(rel)
    parts = p.parts
    if not parts or parts[0] != 'tests':
        return (None, None, None)

    # ── unit test: tests/unit/test_gap_<stem>*.py ──
    if len(parts) >= 2 and parts[1] == 'unit' and p.suffix == '.py':
        stem = p.stem
        gap_name = stem[5:] if stem.startswith('test_') else stem
        if gap_name.startswith(gap_prefix):
            return ('unit', stem, rel)
        return (None, None, None)

    # ── multi-file: tests/e2e_multi/<name>/… (individual file or bare dir) ──
    if len(parts) >= 2 and parts[1] == 'e2e_multi':
        if len(parts) >= 3:
            dirname = parts[2]
            if dirname.startswith(gap_prefix):
                # Commit path is the test dir, whether this entry is a file
                # inside it (parts ≥ 4) or the bare dir itself (parts == 3).
                return ('e2e_multi', dirname, f"tests/e2e_multi/{dirname}/")
        return (None, None, None)

    # ── single-file .f: tests/convert_only/ vs tests/e2e_single/ ──
    if p.suffix.lower() in {'.f', '.f90', '.F', '.F90', '.for', '.f77'} \
            and p.stem.startswith(gap_prefix):
        if len(parts) >= 2 and parts[1] == 'convert_only':
            return ('convert_only', p.stem, rel)
        if len(parts) >= 2 and parts[1] == 'e2e_single':
            return ('e2e_single', p.stem, rel)
        # legacy single-file in any other tests/ subdir
        return ('e2e_single', p.stem, rel)
    return (None, None, None)


def _cleanup_invalid_tests(new_tests: set[str]) -> None:
    """Remove invalid test files/dirs created by a failed gap extraction attempt."""
    tests_dir = PROJECT_ROOT / 'tests'
    for rel in sorted(new_tests, reverse=True):
        # Strip leading tests/ prefix if present (callers may pass bare names or full paths)
        if rel.startswith('tests/'):
            rel = rel[len('tests/'):]
        p = tests_dir / rel
        try:
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
                print(f"    cleaned: {rel}/")
            elif p.exists():
                p.unlink(missing_ok=True)
                print(f"    cleaned: {rel}")
        except OSError as e:
            print(f"    [{_C['yellow']}WARN{_C['reset']}] Could not remove {rel}: {e}")


def _check_and_reconcile_cpp_candidates(
    cpp_candidates: Path, cfg: dict, build_curr: Path,
    stem_status: dict[str, str], mode: str
) -> bool:
    """Check if cpp_candidates is stale vs src/ .py/.h files.

    Compares newest .py/runtime .h mtime against oldest cpp_candidates artifact.
    If stale, purges cpp_candidates and re-runs the pipeline.
    Returns True if reconversion was triggered.
    """
    if not cpp_candidates.exists():
        return False

    done_sentinel = cpp_candidates / '_pipeline_done'

    # Newest .py (excluding runtime/) and newest runtime .h
    newest_py = newest_mtime(PROJECT_ROOT, 'src/**/*.py')
    newest_rt_h = newest_mtime(PROJECT_ROOT, 'src/runtime/*.h')

    # Oldest artifact in cpp_candidates
    oldest_cpp = oldest_mtime(cpp_candidates, '*.cpp', recursive=True)
    if oldest_cpp == 0.0 and done_sentinel.exists():
        oldest_cpp = done_sentinel.stat().st_mtime

    if oldest_cpp == 0.0:
        return False

    py_stale = newest_py > oldest_cpp
    rt_stale = newest_rt_h > oldest_cpp

    if py_stale:
        print(f"    {_C['yellow']}.py newer than cpp_candidates → purging & reconverting{_C['reset']}")
        shutil.rmtree(cpp_candidates)
        builder = _import_build_script(cfg)
        action_f2c(cfg, reset=False, force=False, timeout=7200, explicit=False)
        pass_wip_set = {s for s, st in stem_status.items() if st in (STATE_PASS, STATE_WIP)}
        f2, c2 = builder._get_flags(mode)
        builder._regenerate_makefiles(build_curr, pass_wip_set, f2, c2)
        return True
    elif rt_stale:
        print(f"    {_C['yellow']}runtime .h newer than cpp_candidates → purging all .o{_C['reset']}")
        for sub in ('mis', 'mds', 'bd'):
            d = build_curr / sub
            for f in d.glob('*.o'):
                f.unlink(missing_ok=True)
        return True
    return False



def _symlink_or_copy(src: Path, dst: Path) -> None:
    if dst.is_symlink() or dst.exists():
        dst.unlink()
    try:
        dst.symlink_to(src.resolve())
    except OSError:
        shutil.copy2(str(src), str(dst))


def _parse_bench_counts(output: str) -> dict:
    """Parse benchmark output into {p, diff, timeout, crash} counts."""
    result = {'p': 0, 'diff': 0, 'timeout': 0, 'crash': 0}
    for line in output.splitlines():
        s = line.strip()
        # Lines: "CRASHED(exit=-11)   D11-01-1A       0.5s"
        #        "FAIL        D11-01-1B       10 diffs"
        #        "TIMEOUT     T03-13-1A       10.0s"
        if s.startswith('CRASHED'):
            result['crash'] += 1
        elif s.startswith('TIMEOUT') or s.startswith('SLOW'):
            result['timeout'] += 1
        elif s.startswith('FAIL '):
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
                         incremental: bool = False,
                         origin_dir: Path | None = None) -> tuple[bool, str, str, float]:
    """Build + benchmark. Returns (ok, output, fail_details, bench_elapsed).

    *stem_status* is the FULL state dict — PASS+WIP use .cpp, everything else uses .f.
    """
    builder = _import_build_script(cfg)
    state = {'stem_status': stem_status}

    ok, build_output = builder._build_mixed(
        build_dir, state, jobs, fflags, cxxflags,
        clean=False, incremental=incremental,
        cpp_candidates_dir=cpp_candidates)
    if not ok:
        return False, build_output, '', 0.0

    exe_path = build_dir / 'bin' / builder.BINARY_NAME
    bench_start = time.monotonic()
    bench_output, bench_ok = _run_benchmark_suite(exe_path, cfg=cfg,
                                                  origin_dir=origin_dir)
    bench_elapsed = time.monotonic() - bench_start
    build_output += '\n' + bench_output

    fail_lines = [l.strip() for l in bench_output.splitlines()
                  if l.strip().startswith((STATE_CRASHED, STATE_TIMEOUT, STATE_SLOW, 'FAIL '))]
    fail_details = '; '.join(fail_lines) if fail_lines else ''

    if not fail_lines:
        if not bench_ok:
            fail_details = 'DIFF (unknown)'
    return True, build_output, fail_details, bench_elapsed


def _color_status(s: str) -> str:
    c = _STATUS_COLOR.get(s, '')
    r = _C['reset']
    return f"{c}{s}{r}" if c else s


# ── Guard helpers ────────────────────────────────────────────
def _categorize_paths(paths: list[str]) -> dict:
    """Split file paths into pre-defined directory categories.

    Returns:
        src:     {'runtime': [...], 'non_runtime': [...], 'all': [...]}
        tests:   {'by_stem': {stem: [...]}, 'all': [...]}
        nastran, build_nastran, other: [...]
    """
    src_runtime, src_other = [], []
    tests_by_stem: dict[str, list[str]] = {}
    tests_all, nastran, build_nastran, other = [], [], [], []
    for p in paths:
        if p.startswith('src/runtime/'):
            src_runtime.append(p)
        elif p.startswith('src/'):
            src_other.append(p)
        elif p.startswith('tests/'):
            tests_all.append(p)
            rel = p[len('tests/'):]
            # stem from first path component, strip extension
            stem = rel.split('/')[0]
            stem = stem.rsplit('.', 1)[0] if '.' in stem else stem
            tests_by_stem.setdefault(stem, []).append(p)
        elif p.startswith('benchmarks/NASTRAN-95/'):
            nastran.append(p)
        elif p.startswith('build_nastran'):
            build_nastran.append(p)
        else:
            other.append(p)
    return {
        'src': {'runtime': src_runtime, 'non_runtime': src_other,
                'all': src_runtime + src_other},
        'tests': {'by_stem': tests_by_stem, 'all': tests_all},
        'nastran': nastran,
        'build_nastran': build_nastran,
        'other': other,
    }


def _git_status_all() -> dict:
    """Single git status --porcelain call returning all change categories.

    Top-level keys ('modified', 'untracked', 'deleted', 'staged', 'all')
    contain flat lists for simple iteration.
    ``by_type`` → same keys, each pre-categorized via ``_categorize_paths``
    into ``{src: {runtime, non_runtime}, tests: {by_stem, all}, ...}``.

    Example::
        gs = _git_status_all()
        gs['by_type']['modified']['tests']['all']    # modified tests/
        gs['by_type']['untracked']['tests']['by_stem']['gap_rfopen']  # untracked files for one stem
        gs['by_type']['modified']['src']['runtime']  # modified src/runtime/*.h
    """
    gs = git_status(PROJECT_ROOT)
    gs['by_type'] = {
        'modified': _categorize_paths(gs['modified']),
        'untracked': _categorize_paths(gs['untracked']),
        'deleted': _categorize_paths(gs['deleted']),
        'staged': _categorize_paths(gs['staged']),
    }
    return gs


def _verify(condition: bool, fail_msg: str, rollback_dir: str = '') -> bool:
    """If condition is False, print fail_msg, rollback if dir given, return False."""
    if not condition:
        print(f"    [{_C['red']}VERIFY FAIL{_C['reset']}] {fail_msg}")
        if rollback_dir:
            print(f"    [{_C['yellow']}rollback{_C['reset']}] git checkout -- {rollback_dir}/ ...")
            git_checkout(PROJECT_ROOT, [rollback_dir + '/'])
        return False
    print(f"    [{_C['green']}VERIFY OK{_C['reset']}] {fail_msg}")
    return True

def _run_agent_wrapper(prompt: str, label: str, agent: str = None,
                       env: dict = None, continue_session: bool = True) -> int:
    """Run agent (profile name/args from config.json) with prompt."""
    print(f"    [{_C['cyan']}agent{_C['reset']}] {label} ...")
    return run_agent(prompt, agent=agent, cwd=PROJECT_ROOT,
                     continue_session=continue_session, env=env)


def _verify_unit_test_fails(test_file: Path) -> bool:
    """Return True if ``pytest <test_file>`` FAILS (the gap unit test
    reproduces the deepf2c bug).  A passing unit test is invalid — the TDD
    fix must make it green."""
    print(f"    [{_C['cyan']}verify{_C['reset']}] pytest {test_file} ...")
    vr = subprocess.run([sys.executable, '-m', 'pytest', str(test_file),
                         '-q', '-p', 'no:cacheprovider', '--no-cov'],
                        capture_output=True, text=True, cwd=PROJECT_ROOT,
                        timeout=180)
    vout = (vr.stdout or '') + (vr.stderr or '')
    for line in vout.splitlines()[-12:]:
        print(f"      | {line}")
    if vr.returncode != 0:
        print(f"    [{_C['green']}VERIFY{_C['reset']}] unit test {test_file.name} FAILs (expected)")
        return True
    print(f"    [{_C['red']}VERIFY FAIL{_C['reset']}] unit test {test_file.name} PASSES — invalid test case")
    return False


def _verify_test_fails(test_name: str) -> bool:
    """Return True if run.py <test> shows FAIL or DIFF (deepf2c fails)."""
    print(f"    [{_C['cyan']}verify{_C['reset']}] run.py --filter {test_name} ...")
    vr = subprocess.run([sys.executable, 'scripts/run.py', test_name],
                        capture_output=True, text=True, cwd=PROJECT_ROOT, timeout=180)
    vout = (vr.stdout or '') + (vr.stderr or '')
    # Print run.py output so the user sees the result
    for line in vout.splitlines():
        print(f"      | {line}")
    # run.py exits non-zero on build failures, but exits 0 on DIFF
    # (due to diffs=[] reset in run.py).  Read the raw CTest log to catch DIFF.
    # build_test* dirs are cleaned at edd loop start, so any ***Failed here
    # is from the current run.
    # If run.py says "test(s) not found", the test file doesn't exist — fail.
    if 'test(s) not found' in (vr.stdout or '') + (vr.stderr or ''):
        print(f"    [{_C['red']}VERIFY FAIL{_C['reset']}] Test {test_name} not found — invalid test case")
        return False
    failed = (vr.returncode != 0)
    if not failed:
        for bd in PROJECT_ROOT.glob('build_test*'):
            ctest_log = bd / 'ctest_output.log'
            if ctest_log.exists() and '***Failed' in ctest_log.read_text():
                failed = True
                break
    if failed:
        print(f"    [{_C['red']}VERIFY{_C['reset']}] deepf2c FAILs on {test_name} (expected)")
    else:
        print(f"    [{_C['red']}VERIFY FAIL{_C['reset']}] deepf2c PASSES on {test_name} — invalid test case")
    return failed

def _verify_test_passes_fortran(test_name: str) -> bool:
    """Return True if Fortran reference executable exists, or a cached .txt
    proves Fortran already built and ran successfully.

    Searches all build_test* directories for binaries, and tests/ for cached
    output files (run.py skips Fortran build when cache is fresh).
    """
    # Check for Fortran binary in any build_test* directory
    for build_dir in sorted(PROJECT_ROOT.glob('build_test*')):
        if not build_dir.is_dir():
            continue
        for fc in ('ifort', 'gfortran'):
            exe = build_dir / 'gen' / test_name / f'f2c_{test_name}_{fc}'
            if exe.exists():
                print(f"    [{_C['green']}VERIFY PASS{_C['reset']}] Fortran binary found for {test_name} ({build_dir.name}/{fc})")
                return True

    # Fallback: check for cached Fortran output .txt (run.py skips Fortran
    # build when a fresh cache exists — the .txt itself proves Fortran works)
    for txt in sorted((PROJECT_ROOT / 'tests').glob(f'{test_name}_*.txt')):
        if txt.stat().st_size > 0:
            print(f"    [{_C['green']}VERIFY PASS{_C['reset']}] Fortran cached output found for {test_name} ({txt.name})")
            return True

    print(f"    [{_C['red']}VERIFY FAIL{_C['reset']}] Fortran binary NOT found for {test_name}")
    return False

def _run_full_regression() -> tuple[int, str]:
    """Run python3 run.py full regression. Print output and return (exit_code, output)."""
    print(f"    [{_C['cyan']}regression{_C['reset']}] python3 run.py ...")
    r = subprocess.run([sys.executable, 'scripts/run.py'], capture_output=True, text=True,
                       cwd=PROJECT_ROOT, timeout=3600)
    out = (r.stdout or '') + '\n' + (r.stderr or '')
    for line in out.splitlines():
        print(f"      | {line}")
    return (r.returncode, out)

def _advance_next_todo(stem_status: dict, build_curr: Path) -> Optional[str]:
    """Mark first TODO stem as WIP, delete its .o, save. Return key or None."""
    for k in stem_status:
        if stem_status[k] == STATE_TODO:
            stem_status[k] = STATE_WIP
            sd, fn = k.split('/', 1)
            (build_curr / sd / f'{Path(fn).stem}.o').unlink(missing_ok=True)
            return k
    return None

def _parse_error_tag(fail_details: str, bc: dict) -> tuple[str, int]:
    """Parse benchmark fail_details into (tag_name, count)."""
    if STATE_TIMEOUT in fail_details:
        return STATE_TIMEOUT, bc['timeout']
    if not fail_details:
        return STATE_PASS, bc['p']
    first = fail_details.split(';')[0].strip()
    raw = first.split()[0].rstrip(':')
    if raw.startswith(STATE_CRASHED):
        return STATE_CRASHED, bc.get('crash', 0)
    if raw.startswith('FAIL'):
        return STATE_DIFF, bc.get('diff', 0)
    if raw in (STATE_DIFF, STATE_TIMEOUT, STATE_SLOW):
        return raw, bc.get(raw.lower(), 0)
    return STATE_DIFF, bc.get('diff', 0)

def _run_benchmark_suite(exe_path: Path, timeout: int = 120,
                          cfg: dict | None = None,
                          origin_dir: Path | None = None,
                          keep_going: bool = False) -> tuple[str, bool]:
    """Run the configured benchmark suite. Returns (output, ok).

    *origin_dir*, when given, is passed as ``--baseline`` so comparisons
    use the generated origin instead of the project's bundled goldens.
    """
    bscript = _benchmark_script(cfg or {})
    cmd = [sys.executable, '-u', str(bscript), '-x', str(exe_path),
           '--timeout', '10']
    if origin_dir is not None:
        cmd += ['--baseline', str(origin_dir)]
    if keep_going:
        cmd += ['-k']
    if 'nastran95' in str(bscript):
        cmd += ['--max-test-time', '30', '--retry', '3']
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, cwd=PROJECT_ROOT, start_new_session=True)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return (stdout or '') + '\n' + (stderr or ''), (proc.returncode == 0)
    except subprocess.TimeoutExpired:
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            proc.kill()
        stdout, stderr = proc.communicate()
        return (stdout or '') + '\n' + (stderr or ''), False

# ── Strategies ────────────────────────────────────────────────
# clean     — delete curr each iteration, full rebuild (slowest)
# overwrite — keep curr, delete only WIP .o, no latest (default)
# baseline  — copy curr→latest on PASS, keep .o in curr

def _origin_ready(origin_dir: Path) -> bool:
    """True if *origin_dir* already holds generated golden .out files."""
    return bool(origin_dir.exists()) and any(origin_dir.rglob('*.out'))


def _save_origin(results_dir: Path, origin_dir: Path) -> int:
    """Copy generated .out files from *results_dir* to *origin_dir*.

    Returns the number of files copied.  layout: <name>/<stem>.out
    (the same layout the benchmark expects from --baseline).
    """
    if not results_dir.exists():
        return 0
    n = 0
    for out in results_dir.rglob('*.out'):
        if out.name == 'golden.out':
            continue  # benchmark helper symlink — not a test output
        rel = out.relative_to(results_dir)
        dst = origin_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(out), str(dst))
        n += 1
    return n


def _ensure_origin(cfg: dict, origin_dir: Path, mode: str = 'debug',
                   timeout: int = 1800) -> bool:
    """Before the EDD loop runs, make sure ``$BUILD_DIR/origin/`` exists.

    All build parameters are derived internally from *cfg* — the caller only
    supplies the config and the origin directory.  The origin is generated by
    building the ORIGINAL (un-replaced) project and running the full test
    suite on it — NOT by using the project's bundled golden files.  If the
    origin already exists, it is reused as-is.  Returns True when the origin
    is ready, False if generation failed.
    """
    if _origin_ready(origin_dir):
        print(f"{_ts()} origin {origin_dir} already exists — using directly")
        return True

    origin_dir = Path(origin_dir).resolve()
    print(f"{_ts()} origin missing — generating from original build ...")
    builder = _import_build_script(cfg)
    fflags, _cxxflags = builder._get_flags(mode)
    jobs = cfg.get('jobs') or 1
    build_dir = origin_dir.parent / '_origin_tmp'
    if build_dir.exists():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    builder._setup_build_dir(build_dir, cpp_candidates_dir=None)
    ok, build_output = builder._build_fort(build_dir, jobs, fflags, clean=True)
    if not ok:
        print(f"{_ts()} {_C['red']}ERROR:{_C['reset']} origin build failed — cannot run EDD loop")
        return False
    exe_path = build_dir / 'bin' / builder.BINARY_NAME
    # Run the FULL suite on the original.  origin_dir doesn't exist yet, so
    # no golden is compared; -k keeps going so every test's .out is captured.
    bench_output, _ = _run_benchmark_suite(exe_path, timeout=timeout, cfg=cfg,
                                           origin_dir=origin_dir, keep_going=True)
    bc = _parse_bench_counts(bench_output)
    if bc['crash'] > 0 or bc['timeout'] > 0:
        print(f"{_ts()} {_C['red']}ERROR:{_C['reset']} origin run failed "
              f"({bc['crash']} crash, {bc['timeout']} timeout) — cannot proceed")
        return False
    n = _save_origin(build_dir / 'benchmark_results', origin_dir)
    print(f"{_ts()} origin generated: {origin_dir} ({n} .out files)")
    return True


def _run_fix_for_stem(
    cfg: dict, stem_status: dict, key: str, status: str,
    fail_details: str, log_path: Path, build_curr: Path, mode: str,
    fix_attempts: dict, agent: str | None,
    me: str, agent_name: str, builder, cpp_candidates: Path, save,
    baseline: bool = False,
) -> str:
    """Run the extract-gap -> TDD -> commit -> reconvert fix flow for one stem.

    *key* (``subdir/fname``) is the stem attributed as the source of the
    failure *status*/*fail_details* whose build log is *log_path*.  When
    *baseline* is True, *key* is the virtual _BASELINE_KEY: no stem is
    attributed, the agent analyzes the build/benchmark log directly, and any
    ``gap_*`` test it creates is accepted.  Returns 'retry' when the flow
    failed to extract/verify a gap test (the stem is left as STATE_WIP for
    immediate re-verification), 'done' when the fix completed (stem left as
    STATE_WIP for re-verification), and 'giveup' when MAX_FIX_ATTEMPTS is
    exhausted (stem status left untouched).
    """
    n_attempts = fix_attempts.get(key, 0)
    if n_attempts >= MAX_FIX_ATTEMPTS:
        return 'giveup'
    fix_attempts[key] = n_attempts + 1
    src_before = snapshot_mtimes(PROJECT_ROOT, 'src')
    subdir, fname = key.split('/', 1)
    next_stem = Path(fname).stem
    # ── Collect context for the agent ──
    fail_summary = fail_details if fail_details else status
    # Source file path
    src_file = ""
    for sd in cfg.get('source_dirs', []):
        for ext in ('.f', '.f90', '.F', '.F90'):
            p = Path(sd) / f'{next_stem}{ext}'
            if p.exists():
                src_file = str(p.resolve())
                break
        if src_file:
            break
    # Build log path (agent reads file directly)
    build_log = str(log_path)

    # ── Phase 1+2 loop: extract + verify (up to MAX_VERIFY_RETRIES) ──
    all_valid = False
    new_test_names = set()
    for verify_attempt in range(MAX_VERIFY_RETRIES):
        if verify_attempt > 0:
            print(f"    [{_C['cyan']}fix phase 1 retry{_C['reset']}] Verify attempt {verify_attempt+1}/{MAX_VERIFY_RETRIES} ...")

        # ── Phase 1: extract-edd-gap ──────────────
        prompt_json = json.loads((PROJECT_ROOT / 'config.json').read_text())
        prompt = ''
        if verify_attempt > 0:
            prompt += (
                f"**注意：这是你第{verify_attempt+1}次尝试生成最小复现案例，"
                f"前面生成的案例已经被弃用了。事实证明前面的尝试和已有复现案例都没有抓住关键问题，"
                f"请换一种思路重新生成。不要在前面的基础上修修补补。**\n\n")
        if baseline:
            prompt += (
                f"**注意：这是 baseline 失败（整个 PASS 集合的混合构建 + benchmark），"
                f"不是单个 stem 的 .f→.cpp 转换失败，没有预设的归因 stem。\n"
                f"请直接分析上述构建日志中的 build/benchmark 输出，定位真正出问题的 "
                f"stem（.cpp 编译/链接错误，或 benchmark 失败用例对应的转换），"
                f"据此提炼最小复现案例。\n"
                f"测试命名：定位到具体 stem 时使用 gap_<stem>，无法定位时使用 "
                f"gap_baseline（同名案例按 _2、_3 依次递增）。**\n\n")
        prompt += '\n'.join(prompt_json['prompt']['error_to_gap']).format(
            stem=next_stem, subdir=subdir, fail_summary=fail_summary,
            src_file=src_file, build_log=build_log)
        print(f"    [{_C['cyan']}fix phase 1/4{_C['reset']}] extract-edd-gap for {key} (attempt {verify_attempt+1}/{MAX_VERIFY_RETRIES}) ...")
        rc = _run_agent_wrapper(prompt,
            f"extract-edd-gap for {key}",
            agent=agent,
            continue_session=(verify_attempt > 0))
        if rc != 0:
            print(f"    [{_C['red']}FAIL{_C['reset']}] Agent returned non-zero")
            _gs_fail = _git_status_all()
            _cleanup_invalid_tests(set(_gs_fail['by_type']['untracked']['tests']['all']))
            break

        # ── Verify A: agent must NOT modify protected paths ──
        gs = _git_status_all()
        t = gs['by_type']
        gap_prefix = f'gap_{next_stem}' if not baseline else 'gap_'

        # Check tests/ — forbid modifying/deleting existing tests
        # (files belonging to THIS stem's gap_* tests are exempt)
        old_test_mods = [f for f in t['modified']['tests']['all'] + t['deleted']['tests']['all']
                         if not _is_gap_test_path(f, gap_prefix)]
        if not _verify(not old_test_mods,
                f'Agent modified existing test files: {old_test_mods}', 'tests'):
            _cleanup_invalid_tests(set(t['untracked']['tests']['all']))
            if verify_attempt < MAX_VERIFY_RETRIES - 1:
                continue
            break

        # Check src/ (runtime + non-runtime)
        src_mods = t['modified']['src']['all'] + t['untracked']['src']['all']
        if not _verify(not src_mods,
                f'Agent modified src/: {src_mods}', 'src'):
            _cleanup_invalid_tests(set(t['untracked']['tests']['all']))
            if verify_attempt < MAX_VERIFY_RETRIES - 1:
                continue
            break

        # Check NASTRAN source/
        if not _verify(not (t['modified']['nastran'] + t['untracked']['nastran']),
                f'Agent modified NASTRAN source: {t["modified"]["nastran"] + t["untracked"]["nastran"]}',
                'benchmarks/NASTRAN-95/source'):
            _cleanup_invalid_tests(set(t['untracked']['tests']['all']))
            if verify_attempt < MAX_VERIFY_RETRIES - 1:
                continue
            break

        # Check build_nastran/
        if not _verify(not (t['modified']['build_nastran'] + t['untracked']['build_nastran']),
                f'Agent modified build_nastran/: {t["modified"]["build_nastran"] + t["untracked"]["build_nastran"]}'):
            _cleanup_invalid_tests(set(t['untracked']['tests']['all']))
            if verify_attempt < MAX_VERIFY_RETRIES - 1:
                continue
            break

        # Also catch src/ changes via deleted/staged (renames etc.)
        src_all = t['modified']['src']['all'] + t['untracked']['src']['all']
        src_bad = [f for f in gs['all'] if f.startswith('src/') and f not in src_all]
        if not _verify(not src_bad,
                f'Agent changed src/ (non-obvious): {src_bad}', 'src'):
            _cleanup_invalid_tests(set(t['untracked']['tests']['all']))
            if verify_attempt < MAX_VERIFY_RETRIES - 1:
                continue
            break

        # ── Phase 2: Verify changed test cases (new or modified) ──
        print(f"    [{_C['cyan']}fix phase 2/4{_C['reset']}] Verifying changed test cases ...")
        changed_tests = set(t['modified']['tests']['all'] + t['untracked']['tests']['all'] + t['deleted']['tests']['all'])
        if not changed_tests:
            print(f"    [{_C['red']}FAIL{_C['reset']}] No new or modified test under tests/")
            if verify_attempt < MAX_VERIFY_RETRIES - 1:
                continue
            break

        # Collect test names + their real relative paths from the
        # changed files, classified by test format.  The test name
        # always derives from the Fortran stem (rfopen →
        # gap_rfopen, gap_rfopen_2, ...), but the agent may place
        # it in tests/unit/, tests/e2e_single/, tests/convert_only/,
        # or tests/e2e_multi/<name>/ per the extract-f2c-gap format
        # ladder.  Each format is verified and committed
        # separately: unit tests run via pytest (no Fortran exe),
        # convert_only tests need no Fortran binary, e2e_single/
        # e2e_multi need both a failing C++ build AND a passing
        # Fortran reference, and e2e_multi additionally requires
        # CMakeLists.txt + f2c_convert.txt.
        gap_prefix = f'gap_{next_stem}' if not baseline else 'gap_'
        new_test_entries: dict = {}  # format -> {test_name: commit_path}
        for t in changed_tests:
            fmt, tname, cpath = _classify_gap_test_path(t, gap_prefix)
            if fmt and tname:
                new_test_entries.setdefault(fmt, {})[tname] = cpath

        new_test_names = {tn for m in new_test_entries.values() for tn in m}
        new_test_paths = {cp for m in new_test_entries.values() for cp in m.values()}

        if not new_test_names:
            print(f"    [{_C['yellow']}WARN{_C['reset']}] Could not identify test names from: {changed_tests}")
            if verify_attempt < MAX_VERIFY_RETRIES - 1:
                continue
            break

        # ── Verify B: per-format structural checks ──
        all_valid = True
        for fmt in sorted(new_test_entries):
            for tn, cp in sorted(new_test_entries[fmt].items()):
                if fmt == 'e2e_multi':
                    test_dir = PROJECT_ROOT / cp.rstrip('/')
                    missing = [n for n in ('CMakeLists.txt', 'f2c_convert.txt')
                               if not (test_dir / n).exists()]
                    if missing:
                        print(f"    [{_C['red']}VERIFY FAIL{_C['reset']}] {cp} missing: {', '.join(missing)}")
                        all_valid = False
                        break

        # ── Verify C: test must FAIL on deepf2c ──
        invalid_test_names: set[str] = set()
        for fmt in sorted(new_test_entries):
            if not all_valid:
                break
            for tn, cp in sorted(new_test_entries[fmt].items()):
                print(f"    Verifying {tn} ({fmt}) ...")
                if fmt == 'unit':
                    fails = _verify_unit_test_fails(PROJECT_ROOT / cp)
                else:
                    fails = _verify_test_fails(tn)
                if not _verify(fails,
                        f'{fmt} test {tn} does not FAIL — invalid test case'):
                    all_valid = False
                    invalid_test_names.add(tn)
                    break
                if fmt in ('e2e_single', 'e2e_multi'):
                    if not _verify(_verify_test_passes_fortran(tn),
                            f'Fortran binary not found for {tn}'):
                        all_valid = False
                        invalid_test_names.add(tn)
                        break

        if all_valid:
            # ── Verification passed: commit valid test files via commit-gap skill ──
            print(f"    [{_C['cyan']}fix phase 2b/4{_C['reset']}] Committing gap test ...")
            # Use the real relative paths gathered from git status:
            # single-file tests are added by path, multi-file tests
            # by directory (pulls in CMakeLists.txt, f2c_convert.txt,
            # and all .f files together).
            commit_prompt = '\n'.join(
                prompt_json['prompt']['commit_gap']).format(
                stem=next_stem, paths=' '.join(sorted(new_test_paths)),
                description=fail_summary[:60], author=f"{me}/{agent_name}")
            rc = _run_agent_wrapper(commit_prompt,
                                    f"commit-gap for {next_stem}",
                                    agent=agent,
                                    continue_session=False)
            if rc != 0:
                print(f"    [{_C['yellow']}WARN{_C['reset']}] commit-gap skill failed (rc={rc}) — 请人工检查")
            break  # exit retry loop, proceed to Phase 4

        # ── Verification failed: discard only invalid test files ──
        # Only untracked files may be deleted — tracked gap_* tests (already
        # committed, possibly from earlier fixes) must never be removed from
        # the working tree, especially in baseline mode where the prefix
        # matches every gap_* name.
        gap_prefix = f'gap_{next_stem}' if not baseline else 'gap_'
        untracked_tests = set(t['untracked']['tests']['all'])
        gap_test_files = {t for t in changed_tests
                          if t in untracked_tests
                          and _is_gap_test_path(t, gap_prefix)
                          and any(tn in t for tn in invalid_test_names)}
        _cleanup_invalid_tests(gap_test_files)
        if verify_attempt < MAX_VERIFY_RETRIES - 1:
            print(f"    [{_C['yellow']}WARN{_C['reset']}] Verification failed — cleaning up gap files and retrying Phase 1+2")
        else:
            print(f"    [{_C['red']}FAIL{_C['reset']}] Verification failed after {MAX_VERIFY_RETRIES} attempts — cleaned up")
    # ── End of Phase 1+2 retry loop ──

    if not all_valid or not new_test_names:
        # Clean up only uncommitted (untracked) gap test files — tracked
        # gap_* tests are never deleted from the working tree.
        gs_clean = _git_status_all()
        gap_prefix = f'gap_{next_stem}' if not baseline else 'gap_'
        gap_files = {f for f in gs_clean['by_type']['untracked']['tests']['all']
                     if _is_gap_test_path(f, gap_prefix)}
        _cleanup_invalid_tests(gap_files)
        stem_status[key] = STATE_WIP
        (build_curr / subdir / f'{next_stem}.o').unlink(missing_ok=True)
        save()
        return 'retry'

    # ── Phase 4: TDD fix via tdd_loop.py ───────────────────
    print(f"    [{_C['cyan']}fix phase 4/4{_C['reset']}] Running tdd_loop.py for TDD fix ...")
    loop_cmd = [sys.executable, str(PROJECT_ROOT / 'scripts' / 'tdd_loop.py')]
    if agent:
        loop_cmd += ['--agent', agent]
    try:
        lr = subprocess.run(loop_cmd, cwd=PROJECT_ROOT, timeout=7200)
    except subprocess.TimeoutExpired:
        print(f"    [{_C['red']}TIMEOUT{_C['reset']}] tdd_loop.py timed out after 3600s — treating as failure")
        stem_status[key] = STATE_WIP
        (build_curr / subdir / f'{next_stem}.o').unlink(missing_ok=True)
        save()
        return 'retry'

    # ── Verify C: tdd_loop.py MUST NOT modify tests/ ──
    gs_tdd = _git_status_all()
    tt = gs_tdd['by_type']
    tdd_tests_dirty = tt['modified']['tests']['all'] + tt['untracked']['tests']['all'] + tt['deleted']['tests']['all']
    if not _verify(not tdd_tests_dirty,
            f'tdd_loop.py modified tests/: {tdd_tests_dirty}', 'tests'):
        stem_status[key] = STATE_WIP
        save()
        return 'retry'

    # ── Verify D: full regression must PASS ──
    if lr.returncode != 0:
        reg_rc, reg_out = _run_full_regression()
        if not _verify(reg_rc == 0,
                f'Full regression FAILED (exit={reg_rc}):\n{reg_out[-500:]}',
                'src'):
            stem_status[key] = STATE_WIP
            save()
            return 'retry'
    else:
        print(f"    [{_C['green']}OK{_C['reset']}] tdd_loop.py completed — all tests PASS")

    # ── Commit the src/ fix (separate from gap test) ──
    src_dirty = tt['modified']['src']['all'] + tt['untracked']['src']['all']
    if src_dirty:
        commit_msg = f"fix: {key} — {fail_summary[:60]}"
        rc, out = git_commit(PROJECT_ROOT, src_dirty,
                             commit_msg, author=f"{me}/{agent_name}")
        if rc == 0:
            print(f"    [{_C['green']}OK{_C['reset']}] Committed fix: {commit_msg[:80]}")
        else:
            err = out[-200:]
            print(f"    [{_C['yellow']}WARN{_C['reset']}] git commit src/: {err}")

    # ── Reconvert after src/ changes ──────────────────
    src_after = snapshot_mtimes(PROJECT_ROOT, 'src')
    if src_after != src_before:
        print(f"    src/ modified — reconverting all PASS+WIP stems ...")
        if cpp_candidates.exists():
            shutil.rmtree(cpp_candidates)
        action_f2c(cfg, reset=False, force=False, timeout=1800, explicit=False)
        pass_wip2 = {s for s, st in stem_status.items()
                     if st in (STATE_PASS, STATE_WIP)}
        f2, c2 = builder._get_flags(mode)
        builder._regenerate_makefiles(build_curr, pass_wip2, f2, c2)
    else:
        print(f"    src/ unchanged — skipping reconvert")

    # Stay on this stem for re-verification next cycle
    stem_status[key] = STATE_WIP
    (build_curr / subdir / f'{next_stem}.o').unlink(missing_ok=True)
    save()
    print(f"    [{_C['green']}fix done{_C['reset']}] Stem {key} kept as WIP for re-verification")
    return 'done'

def _strategy_next_key(stem_status: dict[str, str]) -> str:
    """Pick next stem: TODO/WIP first, BUILD_FAIL only as fallback."""
    build_fail_key = ''
    for s in stem_status:
        st = stem_status[s]
        if st == STATE_F2C_FAIL:
            continue
        if st in (STATE_TODO, STATE_WIP):
            return s
        if st == STATE_BUILD and not build_fail_key:
            build_fail_key = s
    return build_fail_key


def action_edd(cfg: dict, jobs: int, mode: str = 'debug',
                 resume: bool = False, retry: bool = False,
                 reset: bool = False,
                 keep_going: bool = False, fix: bool = False,
                 agent: str = None,
                 incremental: bool = False,
                 advance: int = None,
                 strategy: str = 'rotate') -> None:
    """1-by-1 incremental replacement loop.

    advance: number of stems to process (None = unlimited).
             If a WIP already exists and advance is 0, exit immediately.

    Strategies:
      clean     — delete curr each time, full rebuild (slowest, safest)
      overwrite — keep curr, delete only WIP .o, no latest
      rotate    — copy curr→latest on PASS, keep .o, advance WIP only
    """
    _reset_ts()
    _load_edd_tuning()
    me = git_config_user_name(PROJECT_ROOT)
    agent_name = load_agent_config(agent)["name"]

    # ── 自动 setup（如果 benchmarks/ 目录不存在）──
    _run_setup_if_needed(cfg)

    target_dir = cfg['target_dir']
    cpp_candidates = target_dir / 'cpp_candidates'
    state_path = target_dir / STATE_FILE
    build_curr = target_dir / 'curr'
    build_latest = target_dir / 'latest'
    log_dir = target_dir / 'f2c_log'
    builder = _import_build_script(cfg)
    fflags, cxxflags = builder._get_flags(mode)

    # Verify clean working tree for critical paths at start.
    # Paths like scripts/, docs/, *.md, *.json may have uncommitted
    # changes (e.g. workflow development) — those are allowed.
    gs_start = _git_status_all()
    critical_dirty = git_dirty(PROJECT_ROOT,
                               ['src/', 'tests/', 'benchmarks/NASTRAN-95/', 'build_nastran'])
    if critical_dirty:
        dirty_list = '\n      '.join(critical_dirty[:20])
        print(f"{_ts()} {_C['red']}ERROR:{_C['reset']} Uncommitted changes in critical paths:")
        print(f"      {dirty_list}")
        if len(critical_dirty) > 20:
            print(f"      ... and {len(critical_dirty) - 20} more")
        sys.exit(1)
    # Warn about non-critical dirt but don't block
    non_critical = [f for f in gs_start['all'] if f not in critical_dirty]
    if non_critical:
        print(f"{_ts()} {_C['yellow']}NOTE:{_C['reset']} Non-critical paths have uncommitted changes "
              f"({len(non_critical)} file(s)) — continuing")

    # Clean build log directory at start of every edd loop run
    if log_dir.exists():
        shutil.rmtree(log_dir)
        print(f"{_ts()} Cleaned {log_dir}")

    # Purge all build_test* dirs so _verify_test_fails doesn't pick up stale
    # ***Failed from previous runs with different FC/int8 configs.
    for bd in PROJECT_ROOT.glob('build_test*'):
        if bd.is_dir():
            shutil.rmtree(bd)
            print(f"{_ts()} Purged {bd.name}")

    # Must have pipeline output before prod — auto-run f2c if missing
    if not cpp_candidates.exists() or not list(cpp_candidates.rglob('*.cpp')):
        print(f"{_ts()} cpp_candidates not found — auto-running f2c pipeline ...")
        action_f2c(cfg, reset=(not resume), force=False, timeout=7200, explicit=False)

    # Load state
    _STATE_ALIAS = {'FAIL': STATE_BUILD}  # legacy normalization
    if state_path.exists():
        print(f"{_ts()} Reading {state_path}")
        raw = json.loads(state_path.read_text()).get('stem_status', {})
        # Drop the virtual baseline-fix key if a previous run was interrupted
        # mid-fix (it must never become a real stem).
        stem_status = {k: _STATE_ALIAS.get(v, v) for k, v in raw.items()
                       if k != _BASELINE_KEY}
        if reset:
            for k in list(stem_status.keys()):
                stem_status[k] = STATE_TODO
            print(f"{_ts()} --reset: all {len(stem_status)} stems → TODO")
        if retry and not reset:
            for k in list(stem_status.keys()):
                if stem_status[k] in RETRY_RESET_STATES:
                    stem_status[k] = STATE_TODO
            n_reset = sum(1 for v in stem_status.values() if v == STATE_TODO)
            print(f"{_ts()} --retry: reset {len(RETRY_RESET_STATES)} state types → {n_reset} TODO")
    else:
        stem_status = {}

    # Build stem list from source dirs
    all_sources = convert_project.scan_sources(cfg['source_dirs'])
    stem_to_subdir = convert_project.build_stem_map(all_sources, cfg['source_dirs'])
    for src in all_sources:
        key = f"{stem_to_subdir[src.stem]}/{src.name}"
        if key not in stem_status:
            stem_status[key] = STATE_TODO

    def _save():
        canonical = {k: _STATE_ALIAS.get(v, v) for k, v in stem_status.items()}
        state = {'stem_status': canonical, 'updated': time.strftime('%Y-%m-%d %H:%M:%S')}
        state_path.write_text(json.dumps(state, indent=2) + '\n')

    log_dir.mkdir(parents=True, exist_ok=True)
    fix_attempts: dict[str, int] = {}

    # -k=keep_going: fallback to Fortran on failure; default: keep .cpp
    no_fallback = not keep_going

    # Per-strategy defaults
    incr = strategy in ('overwrite', 'rotate')  # incremental unless clean
    use_latest = (strategy == 'rotate')

    # ── Ensure origin reference exists (generated from the ORIGINAL build) ──
    origin_dir = target_dir / 'origin'
    if not _ensure_origin(cfg, origin_dir, mode=mode, timeout=1800):
        sys.exit(1)

    print(f"{_ts()} EDD loop — {len(stem_status)} stems, strategy={strategy}")
    print(f"{_ts()} curr={build_curr}" + (f", latest={build_latest}" if use_latest else ""))

    # ── Main loop ──
    n_processed = 0

    def _fmt_stats() -> str:
        """Format the stats line from current stem_status: PASS | BUILD_FAIL | runtime_fail | F2C_FAIL."""
        _n_pass = sum(1 for v in stem_status.values() if v == STATE_PASS)
        _n_bf   = sum(1 for v in stem_status.values() if v == STATE_BUILD)
        _n_be   = sum(1 for v in stem_status.values() if v in _RUNTIME_FAILS)
        _n_ff   = sum(1 for v in stem_status.values() if v == STATE_F2C_FAIL)
        total = _n_pass + _n_bf + _n_be + _n_ff
        if not total:
            return (f"[{_C['green']}0(0.0%){_C['reset']} | {_C['red']}0(0.0%){_C['reset']} | "
                    f"{_C['yellow']}0(0.0%){_C['reset']} | {_C['blue']}0(0.0%){_C['reset']}] 0")
        pp = _n_pass * 100.0 / total
        bp = _n_bf * 100.0 / total
        ep = _n_be * 100.0 / total
        fp = _n_ff * 100.0 / total
        return (f"[{_C['green']}{_n_pass}({pp:.1f}%){_C['reset']} | "
                f"{_C['red']}{_n_bf}({bp:.1f}%){_C['reset']} | "
                f"{_C['yellow']}{_n_be}({ep:.1f}%){_C['reset']} | "
                f"{_C['blue']}{_n_ff}({fp:.1f}%){_C['reset']}] {total}")
    while True:
        n_pass = sum(1 for st in stem_status.values() if st == STATE_PASS)
        has_wip = any(v == STATE_WIP for v in stem_status.values())
        is_baseline = not has_wip
        # advance=0 and has WIP → exit without baseline
        if advance == 0 and has_wip:
            print(f"{_ts()} --advance=0 and WIP exists — exiting")
            break

        if is_baseline:
            # ═══════════════════════════════════════════════════════════
            # Baseline iteration — full clean build from scratch
            # ═══════════════════════════════════════════════════════════
            n_f2c_fail = sum(1 for v in stem_status.values() if v == STATE_F2C_FAIL)
            print(f"  {'─' * 56}")
            print(f"  [{_color_status('baseline')}]")
            print(f"    {_fmt_stats()} stems")
            _reset_step_ts()
            print(f"    {_C['yellow']}baseline build → purging {build_curr}{_C['reset']}")
            if build_curr.exists():
                shutil.rmtree(build_curr)

            # Check cpp_candidates staleness before every build
            _check_and_reconcile_cpp_candidates(cpp_candidates, cfg, build_curr, stem_status, mode)

            build_curr.mkdir(parents=True, exist_ok=True)
            builder._setup_build_dir(build_curr, cpp_candidates_dir=cpp_candidates)

            # Build + benchmark
            b_start = time.monotonic()
            if n_pass == 0:
                # Pure Fortran baseline — compare against the pre-generated
                # baseline dir (NOT the project's bundled goldens).
                ok, fort_build_output = builder._build_fort(build_curr, jobs, fflags, clean=True)
                if ok:
                    exe_path = build_curr / 'bin' / builder.BINARY_NAME
                    bench_output, _ = _run_benchmark_suite(exe_path, timeout=120, cfg=cfg,
                                                           origin_dir=origin_dir)
                    build_output = fort_build_output + '\n' + bench_output
                else:
                    build_output = fort_build_output
            else:
                # Mixed baseline
                ok, build_output, fail_details, bench_elapsed = _build_and_benchmark(
                    stem_status, cfg, build_curr, cpp_candidates,
                    fflags, cxxflags, jobs, incremental=False, origin_dir=origin_dir)
            b_elapsed = time.monotonic() - b_start
            _write_log(log_dir / 'baseline.log', build_output)

            # Parse benchmark
            bc = _parse_bench_counts(build_output)
            if not ok:
                baseline_status = STATE_BUILD
            elif bc['crash'] > 0:
                baseline_status = STATE_CRASHED
            elif bc['timeout'] > 0:
                baseline_status = STATE_TIMEOUT
            elif bc['diff'] > 0:
                baseline_status = STATE_DIFF
            else:
                baseline_status = STATE_PASS

            tag = baseline_status.lower()
            cnt = bc.get(tag if tag in ('crash', 'timeout', 'diff') else 'p', bc['p'])
            bench_tag = f"{_color_status(baseline_status)}({cnt})" if cnt else _color_status(baseline_status)
            print(f"    {_ts(step_override=b_elapsed)} {_STATUS_COLOR.get(baseline_status, '')}baseline {_color_status(baseline_status)}")
            if baseline_status != STATE_BUILD:
                print(f"    {_ts()} benchmark {bench_tag}")
            print(f"    {_ts()} log: {log_dir / 'baseline.log'}")

            # Baseline failure → abort immediately (even with -k), unless
            # --fix is active: run the fix flow with the virtual baseline
            # key so the agent analyzes the build/benchmark log directly
            # (no stem is pre-attributed), then re-run the baseline to
            # verify the whole PASS set again.
            if baseline_status != STATE_PASS:
                # Pure-Fortran baseline failures (no PASS stem, so no .cpp
                # involved) are not conversion bugs — nothing to auto-fix.
                if fix and n_pass > 0 and baseline_status in FIX_TRIGGER_STATES:
                    fail_lines = [l.strip() for l in build_output.splitlines()
                                  if l.strip().startswith((STATE_CRASHED, STATE_TIMEOUT, STATE_SLOW, 'FAIL '))]
                    baseline_fail_details = '; '.join(fail_lines) if fail_lines else baseline_status
                    print(f"    {_ts()} baseline {_color_status(baseline_status)} — "
                          f"auto-fixing via build/benchmark log analysis")
                    outcome = _run_fix_for_stem(
                        cfg, stem_status, _BASELINE_KEY, baseline_status,
                        baseline_fail_details, log_dir / 'baseline.log',
                        build_curr, mode, fix_attempts, agent, me, agent_name,
                        builder, cpp_candidates, _save, baseline=True)
                    if outcome == 'giveup':
                        print(f"    {_ts()} {_C['red']}Baseline {_color_status(baseline_status)} — "
                              f"auto-fix gave up after {MAX_FIX_ATTEMPTS} attempts — aborting{_C['reset']}")
                        sys.exit(1)
                    # The fix flow left the virtual key as WIP; drop it (it
                    # is not a real stem) and re-run the baseline.  A 'retry'
                    # outcome means no gap test was extracted — the re-run
                    # simply retriggers the fix flow until MAX_FIX_ATTEMPTS.
                    stem_status.pop(_BASELINE_KEY, None)
                    _save()
                    print(f"    {_ts()} fix flow {outcome} — re-running baseline")
                    continue
                print(f"    {_ts()} {_C['red']}Baseline {_color_status(baseline_status)} — aborting{_C['reset']}")
                sys.exit(1)

            # Baseline PASS — mark first TODO as WIP so next iteration has work
            if advance == 0:
                # advance=0: baseline only, don't advance
                print(f"{_ts()} --advance=0 — baseline done, exiting")
                break
            if not _advance_next_todo(stem_status, build_curr):
                print(f"{_ts()} All stems processed — exiting")
                _save()
                break
            _save()
            if use_latest:
                if build_latest.exists():
                    shutil.rmtree(build_latest)
                shutil.copytree(str(build_curr), str(build_latest), symlinks=True)
                print(f"    copied curr → latest")
            continue

        # ═══════════════════════════════════════════════════════════
        # Normal iteration — single WIP stem
        # ═══════════════════════════════════════════════════════════
        if advance is not None and n_processed >= advance:
            print(f"{_ts()} --advance={advance} — processed {n_processed} stems, exiting")
            break
        next_key = _strategy_next_key(stem_status)
        if not next_key:
            break

        subdir, fname = next_key.split('/', 1)
        next_stem = Path(fname).stem
        old_status = stem_status[next_key]

        if old_status in (STATE_TODO, STATE_BUILD):
            stem_status[next_key] = STATE_WIP
            fix_attempts[next_key] = 0
            _save()

        pass_wip = {s for s, st in stem_status.items() if st in (STATE_PASS, STATE_WIP)}
        n_cpp = len(pass_wip)
        n_f = len(stem_status) - n_cpp

        display_status = stem_status[next_key]
        print(f"  {'─' * 56}")
        print(f"  [{_color_status(display_status)}] {next_key} ({n_cpp} cpp, {n_f} f)")

        # Check cpp_candidates staleness before every build
        _check_and_reconcile_cpp_candidates(cpp_candidates, cfg, build_curr, stem_status, mode)

        # Setup build dir per strategy
        if strategy == 'clean':
            if build_curr.exists():
                shutil.rmtree(build_curr)
        elif use_latest and build_latest.exists() and not build_curr.exists():
            print(f"    copying {build_latest.name} → {build_curr.name} ...")
            shutil.copytree(str(build_latest), str(build_curr), symlinks=True)

        build_curr.mkdir(parents=True, exist_ok=True)
        builder._setup_build_dir(build_curr, cpp_candidates_dir=cpp_candidates)

        # Fresh WIP: delete stale .o so Make rebuilds from .cpp not old Fortran .o
        if old_status in (STATE_TODO, STATE_BUILD):
            (build_curr / subdir / f'{next_stem}.o').unlink(missing_ok=True)

        # Build + benchmark
        _reset_step_ts()
        b_start = time.monotonic()
        build_ok, build_output, fail_details, bench_elapsed = _build_and_benchmark(
            stem_status, cfg, build_curr, cpp_candidates,
            fflags, cxxflags, jobs, incremental=incr, origin_dir=origin_dir)
        b_elapsed = time.monotonic() - b_start
        build_time = b_elapsed - bench_elapsed

        sub_log_dir = log_dir / subdir
        sub_log_dir.mkdir(parents=True, exist_ok=True)
        log_path = sub_log_dir / f'{next_stem}.log'
        _write_log(log_path, build_output)

        # Parse benchmark counts from output
        bc = _parse_bench_counts(build_output)
        tag_name, cnt = _parse_error_tag(fail_details, bc)
        bench_tag = f"{_color_status(tag_name)}({cnt})" if cnt else _color_status(tag_name)

        if not build_ok:
            status = STATE_BUILD
            print(f"    {_ts()} {_STATUS_COLOR.get(status, '')}build {_color_status(status)}  log: {log_path}")
        elif fail_details:
            status = tag_name
            print(f"    {_ts(step_override=build_time)} {_C['green']}build OK{_C['reset']}")
            print(f"    {_ts(step_override=bench_elapsed)} {_STATUS_COLOR.get(tag_name, '')}benchmark {bench_tag}  diff: {build_curr / 'results'}/")
            _reset_step_ts()
        else:
            status = STATE_PASS
            print(f"    {_ts(step_override=build_time)} {_C['green']}build OK{_C['reset']}")
            print(f"    {_ts(step_override=bench_elapsed)} {_STATUS_COLOR.get(tag_name, '')}benchmark {bench_tag}")
            _reset_step_ts()

        # Statistics line — read from current stem_status
        print(f"    {_fmt_stats()} {next_key}")

        n_processed += 1
        # ── PASS ──
        if status == STATE_PASS:
            stem_status[next_key] = STATE_PASS
            # Mark next TODO as WIP (if any)
            _advance_next_todo(stem_status, build_curr)
            _save()
            if use_latest:
                if build_latest.exists():
                    shutil.rmtree(build_latest)
                shutil.copytree(str(build_curr), str(build_latest), symlinks=True)
                print(f"    copied curr → latest")
            continue


 
       # ── FAIL ──
        stem_status[next_key] = status
        # Delete fallback .cpp/.h/.o so make rebuilds this file from .f
        for ext in ('.cpp', '.h'):
            (build_curr / subdir / f'{next_stem}{ext}').unlink(missing_ok=True)
        (build_curr / subdir / f'{next_stem}.o').unlink(missing_ok=True)
        _save()

        if fix and status in FIX_TRIGGER_STATES:
            outcome = _run_fix_for_stem(
                cfg, stem_status, next_key, status, fail_details, log_path,
                build_curr, mode, fix_attempts, agent, me, agent_name,
                builder, cpp_candidates, _save)
            if outcome == 'giveup':
                print(f"    auto-fix gave up after {MAX_FIX_ATTEMPTS} attempts — "
                      f"{next_key} stays {_color_status(status)}")
                # Advance to next TODO on give-up
                _advance_next_todo(stem_status, build_curr)
                _save()
            elif outcome == 'retry':
                # Fix flow failed to extract/verify a gap test — retry this
                # stem next cycle (mirrors the original `continue`).
                continue
        else:
            # Advance to next TODO even on failure (non-fix mode)
            _advance_next_todo(stem_status, build_curr)
            _save()

        if not keep_going:
            # Only one WIP iteration per run, exit after one attempt
            break

    # ── Final summary ──
    n_pass = sum(1 for v in stem_status.values() if v == STATE_PASS)
    n_fail = sum(1 for v in stem_status.values() if v in FAIL_TYPES)
    print(f"\n{_ts()} EDD loop complete: {_color_status(STATE_PASS)} {n_pass}, "
          f"{n_fail} FAIL, {len(stem_status)} total")
    if build_latest.exists():
        print(f"{_ts()} Latest: {build_latest}")


# ═══════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════

def main() -> None:
    parser = argparse.ArgumentParser(
        description='edd-loop — 1-by-1 Incremental Replacement Engine')
    parser.add_argument('--config', '-c', default='f2c_nastran95.json',
                        help='Path to project JSON config (e.g. f2c_nastran95.json)')

    # edd loop flags
    parser.add_argument('--fresh', action='store_true',
                        help='Wipe target directory clean before starting')
    parser.add_argument('--reset', action='store_true',
                        help='Reset ALL stems to TODO before starting')
    parser.add_argument('--resume', action='store_true',
                        help='Resume from saved state')
    parser.add_argument('--retry', action='store_true',
                        help='Reset non-PASS to TODO then resume. Implies --resume.')
    parser.add_argument('-k', '--keep-going', action='store_true',
                        help='Continue after failures')
    parser.add_argument('--fix', action='store_true',
                        help='Auto-fix failures on FAIL/DIFF/TIMEOUT')
    agent_choices = list_agent_names()
    parser.add_argument('--agent', default=agent_choices[0], choices=agent_choices,
                        help='Agent profile name (default: config.json first profile)')
    parser.add_argument('--incremental', '-i', action='store_true',
                        help='Incremental build (preserve .o files)')
    parser.add_argument('-s', '--strategy', choices=['clean', 'overwrite', 'rotate'],
                        default='overwrite',
                        help='Build strategy: clean (delete curr, full rebuild), '
                             'overwrite (keep curr, delete WIP .o only, no latest), '
                             'rotate (copy curr→latest on PASS, keep .o)')

    # shared
    parser.add_argument('--jobs', '-j', type=int, default=cpu_count(),
                        help=f'Parallel jobs (default: {cpu_count()})')
    parser.add_argument('--mode', '-m', choices=['debug', 'release'], default='debug',
                        help='Build mode')
    parser.add_argument('--advance', type=int, default=None,
                        help='Number of stems to process (-1 = unlimited)')
    args = parser.parse_args()

    cfg = load_config(Path(args.config))
    target_dir = cfg['target_dir']

    # Config jobs override (higher priority than CLI --jobs)
    if 'jobs' in cfg:
        args.jobs = cfg['jobs']

    print(f"{_ts()} Config: {Path(args.config).name}")
    print(f"{_ts()} Target: {target_dir}")

    # ── Tee all output to target_dir/edd_loop.log ──
    _install_tee(Path(target_dir) / 'edd_loop.log')

    _reset_ts()

    if args.fresh:
        if target_dir.exists():
            print(f"{_ts()} {_C['red']}--fresh:{_C['reset']} wiping {target_dir} ...")
            shutil.rmtree(target_dir)
            print(f"{_ts()} {_C['green']}--fresh:{_C['reset']} target directory removed")

    print(f"{_ts()} Actions: edd (f2c auto-triggered)")

    if args.retry:
        args.resume = True

    action_edd(cfg, jobs=args.jobs, mode=args.mode,
                 resume=args.resume, retry=args.retry,
                 reset=args.reset,
                 keep_going=args.keep_going,
                 fix=args.fix,
                 agent=args.agent,
                 advance=args.advance,
                 incremental=args.incremental,
                 strategy=args.strategy)


if __name__ == '__main__':
    main()
