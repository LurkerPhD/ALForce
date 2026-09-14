#!/usr/bin/env python3
"""
convert — Generic Fortran→C++ Project Preparation
==================================================
Accepts a JSON config file that describes the project.
1. Scans source tree → generates f2c_state.json
2. Runs deepf2c pipeline → .cpp/.h in cpp_candidates/

Config JSON example (f2c_nastran95.json):
    {
        "source_dirs": ["benchmarks/NASTRAN-95/source/mis", ...],
        "include_dirs": [...],
        "fc": "gfortran",
        "pipeline_args": ["--int8"]
    }

Usage:
    pypy3 convert_project.py --project path/to/f2c_nastran95.json --init
    pypy3 convert_project.py --project path/to/f2c_nastran95.json --resume --force
"""

from __future__ import annotations

import sys
import shutil
import subprocess
import argparse
import json
import time
import threading
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from src.compile_commands import parse_compile_commands

RUN_PIPELINE = PROJECT_ROOT / 'scripts_v2' / 'run_pipeline.py'
STATE_FILE = 'f2c_state.json'

_C = {
    'green': '\033[32m',
    'red': '\033[31m',
    'yellow': '\033[33m',
    'cyan': '\033[36m',
    'reset': '\033[0m',
}


# Use the unified log timing, matching the module name the current
# process already uses: inside an EDD process ``scripts_v2`` is on
# sys.path and the process imports ``edd.log``, so ``from edd.log import``
# reuses the SAME module instance (same step clock).  ``scripts_v2.edd.log``
# is only reached for standalone runs; a local copy is the last resort.
def _import_unified(*names):
    for pkg in ('edd.log', 'scripts_v2.edd.log'):
        try:
            mod = __import__(pkg, fromlist=names)
            if all(hasattr(mod, n) for n in names):
                return mod
        except ImportError:
            continue
    return None


_unified_log = _import_unified('ts', 'reset_ts')
if _unified_log is not None:
    _ts = _unified_log.ts
    _reset_ts = _unified_log.reset_ts
else:
    _START_TS = time.monotonic()
    _STEP_TS = time.monotonic()


    def _ts(step_override: float | None = None) -> str:
        """Combined timestamp + elapsed: ``[HH:MM:SS +step(total)]``."""
        global _STEP_TS
        now = time.monotonic()
        if step_override is not None:
            step = step_override
        else:
            step = now - _STEP_TS
            _STEP_TS = now
        total = now - _START_TS
        return f"[{time.strftime('%H:%M:%S')} +{step:.1f}({total:.1f})]"


    def _reset_ts() -> None:
        global _START_TS, _STEP_TS
        now = time.monotonic()
        _START_TS = now
        _STEP_TS = now


# ═══════════════════════════════════════════════════════════════
# Config
# ═══════════════════════════════════════════════════════════════

def load_project_config(config_path: Path) -> tuple[dict, Path]:
    """Load a project JSON config file.

    Returns (cfg, project_dir) where *project_dir* is the directory
    containing the config JSON — f2c_state.json and cpp_candidates/
    will be created here.  Relative paths in the config are resolved
    against *project_dir*.
    """
    if not config_path.exists():
        print(f"{_ts()} {_C['red']}ERROR:{_C['reset']} config not found: {config_path}",
              file=sys.stderr)
        sys.exit(1)
    cfg = json.loads(config_path.read_text())
    project_dir = config_path.resolve().parent

    required = ['source_dirs', 'include_dirs', 'fc']
    for key in required:
        if key not in cfg:
            print(f"{_ts()} {_C['red']}ERROR:{_C['reset']} {config_path.name}: missing '{key}'",
                  file=sys.stderr)
            sys.exit(1)

    # Resolve relative paths against project_dir
    cfg['source_dirs'] = [
        str(project_dir / d) if not Path(d).is_absolute() else d
        for d in cfg['source_dirs']
    ]
    cfg['include_dirs'] = [
        str(project_dir / d) if not Path(d).is_absolute() else d
        for d in cfg.get('include_dirs', [])
    ]
    cfg.setdefault('pipeline_args', [])
    _append_codegen_conversion_flags(cfg, project_dir)
    if cfg.get('compile_commands'):
        cc = Path(cfg['compile_commands'])
        cfg['compile_commands'] = str(
            project_dir / cc if not cc.is_absolute() else cc)
    return cfg, project_dir


# Fortran flags that change CODE GENERATION and must therefore be applied on
# the conversion side too, in the pipeline's spelling.  Kept in step with the
# project build scripts' own copy of this map.
_CODEGEN_FLAG_MAP = (
    ('-fno-automatic', '--fno-automatic'),
    ('-finit-local-zero', '--finit-local-zero'),
)


def derived_codegen_flags(build_script: Path) -> list:
    """The pipeline flags implied by a project's reference FFLAGS.

    The reference flags live in the project's ``build_script`` module
    (``_get_flags``) — one authority.  Deriving the conversion's flags from
    that same string is what keeps a corpus converted under the flags its
    reference binary was built with; a second hand-written list in a config
    drifts (only NASTRAN's reference passes -finit-local-zero).

    Shared with the edd gate's loader (scripts_v2/edd/config), which drives
    the same conversion through a different config path.

    Best-effort: a build script that cannot be loaded or does not expose
    the derivation yields no flags.
    """
    if not build_script.exists():
        return []
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        f"_projcfg_{build_script.stem}", build_script)
    if spec is None or spec.loader is None:
        return []
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception:
        return []
    derive = getattr(mod, 'codegen_conversion_flags', None)
    return list(derive()) if derive is not None else []


def _append_codegen_conversion_flags(cfg: dict, project_dir: Path) -> None:
    """Add the project's derived code-generation flags to ``pipeline_args``."""
    rel = cfg.get('build_script')
    if not rel:
        return
    args = cfg['pipeline_args']
    for flag in derived_codegen_flags(project_dir / rel):
        if flag not in args:
            args.append(flag)

    # Resolve source_dirs: relative paths → absolute (from project_dir)
    cfg['source_dirs'] = [
        str(project_dir / d) if not Path(d).is_absolute() else d
        for d in cfg['source_dirs']
    ]
    cfg['include_dirs'] = [
        str(project_dir / d) if not Path(d).is_absolute() else d
        for d in cfg.get('include_dirs', [])
    ]
    cfg.setdefault('pipeline_args', [])
    return cfg


# ═══════════════════════════════════════════════════════════════
# Scan
# ═══════════════════════════════════════════════════════════════

def scan_sources(source_dirs: list[str]) -> list[Path]:
    """Return all Fortran source files from *source_dirs*, sorted by path."""
    sources: list[Path] = []
    # Both upper- and lower-case extensions: `Path.glob` is case-sensitive on
    # POSIX, and MYSTRAN ships .F90/.F03 sources (e.g. L1A-BD/BD_PARAM.F90).
    # Dropping them made the dependency index miss their MODULE/USE edges —
    # a producer (USE_IFs/BD_PARAM_USE_IFs) then had no consumer recorded,
    # landed in the wrong layer, and was converted to C++ while its Fortran
    # consumer still needed the .mod (false bad apple / false clean).
    _FORTRAN_PATS = ('*.f', '*.F', '*.f90', '*.F90', '*.f95', '*.F95',
                     '*.f03', '*.F03', '*.f08', '*.F08', '*.for', '*.FOR',
                     '*.f77', '*.F77')
    for d in source_dirs:
        dp = Path(d)
        if not dp.is_dir():
            print(f"{_ts()} {_C['yellow']}[WARNING]{_C['reset']} source dir not found: {d}")
            continue
        for pat in _FORTRAN_PATS:
            for f in sorted(dp.glob(pat)):
                sources.append(f)
    return sources


def scan_sources_for_config(cfg: dict) -> list[Path]:
    """Scan from ``compile_commands`` when present, else from ``source_dirs``."""
    cc = cfg.get('compile_commands')
    if cc:
        return [c.file for c in parse_compile_commands(Path(cc))]
    return scan_sources(cfg.get('source_dirs', []))


def build_stem_map(sources: list[Path], source_dirs: list[str]) -> dict[str, str]:
    """Build {stem: subdir_name} from source paths.

    subdir_name is the last component of the parent directory
    (e.g. ``mis``, ``mds``, ``bd`` for NASTRAN-95).
    """
    return {src.stem: src.parent.name for src in sources}


# ═══════════════════════════════════════════════════════════════
# State generation
# ═══════════════════════════════════════════════════════════════

def generate_state(sources: list[Path], stem_to_subdir: dict[str, str],
                   existing: dict | None = None) -> dict:
    """Generate f2c_state.json contents.

    Keys are relative paths: ``"subdir/stem.ext"``.
    If *existing* is provided (--resume), preserve PASS/WIP and KEY ORDER;
    add new stems as TODO at the end.
    """
    stem_status: dict[str, str] = {}

    # Build set of valid keys from current sources
    valid_keys = {f"{stem_to_subdir[src.stem]}/{src.name}" for src in sources}

    if existing and 'stem_status' in existing:
        old_status = existing['stem_status']
        # Preserve existing keys in their current order (user may have reordered)
        for key, val in old_status.items():
            if key in valid_keys:
                stem_status[key] = val
        # Append any new sources not yet in the state
        for src in sources:
            key = f"{stem_to_subdir[src.stem]}/{src.name}"
            if key not in stem_status:
                stem_status[key] = 'TODO'
    else:
        for src in sources:
            key = f"{stem_to_subdir[src.stem]}/{src.name}"
            stem_status[key] = 'TODO'

    return {
        'stem_status': stem_status,
        'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
    }


# ═══════════════════════════════════════════════════════════════
# Pipeline
# ═══════════════════════════════════════════════════════════════

def _stream_subprocess(cmd: list[str], logf, timeout: int | None) -> int:
    """Run *cmd*, streaming stdout+stderr to *logf* in real time
    (no capture-then-flush).  Returns the exit code.  The pipeline's raw
    output goes ONLY to *logf* — the console stays clean and consistent
    with edd_loop.log (edd_loop's own prints are the only thing on screen)."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, bufsize=1)

    def _drain():
        for line in proc.stdout:
            logf.write(line)
            logf.flush()

    t = threading.Thread(target=_drain, daemon=True)
    t.start()
    if timeout is None:
        proc.wait()
    else:
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            t.join()
            logf.write(f"# TIMEOUT after {timeout}s — killed\n")
            logf.flush()
            print(f"    {_ts()} {_C['red']}Pipeline TIMEOUT after {timeout}s — killed{_C['reset']}")
            return -1
    t.join()
    return proc.returncode


def run_pipeline(sources: list[Path], output_dir: Path, cfg: dict,
                 timeout: int | None = None) -> Path:
    """Convert ALL source files via run_pipeline.py. Streams output to
    pipeline.log in real time (tee). Returns log path."""
    output_dir.mkdir(parents=True, exist_ok=True)
    print(f"    {_ts()} Running deepf2c pipeline on {len(sources)} source files ...")
    cmd = [
        sys.executable, str(RUN_PIPELINE),
        '--to-step', 'transpile',
        '--fc', cfg['fc'],
        '--output-dir', str(output_dir),
        '--force',
    ]
    for inc in cfg.get('include_dirs', []):
        cmd += ['--include-dir', inc]
    for arg in cfg.get('pipeline_args', []):
        cmd.append(arg)
    if cfg.get('compile_commands'):
        cmd += ['--compile-commands', cfg['compile_commands']]
    cmd += [str(s) for s in sources]

    log_path = output_dir.parent / 'pipeline.log'
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open('w') as logf:
        logf.write(
            f"# deepf2c pipeline log\n"
            f"# {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"# command: {' '.join(cmd)}\n")
        logf.flush()
        returncode = _stream_subprocess(cmd, logf, timeout)
        logf.write(f"# return code: {returncode}\n")
    if returncode != 0:
        print(f"    {_ts()} {_C['red']}Pipeline failed!{_C['reset']} Full output written to {log_path}")
        sys.exit(1)
    print(f"    {_ts()} Pipeline complete — log: {log_path}")
    return log_path


def organize_pipeline_output(cpp_candidates: Path, stem_to_subdir: dict[str, str]) -> None:
    """Move flat pipeline output into cpp_candidates/<subdir>/ folders."""
    # Collect all subdir names
    subdirs = set(stem_to_subdir.values())
    for subname in subdirs:
        (cpp_candidates / subname).mkdir(parents=True, exist_ok=True)
    for f in list(cpp_candidates.iterdir()):
        if f.suffix not in ('.cpp', '.h') or f.parent != cpp_candidates:
            continue
        stem = f.stem
        if stem in stem_to_subdir:
            sub = stem_to_subdir[stem]
            dst = cpp_candidates / sub / f.name
            if not dst.exists():
                shutil.move(str(f), str(dst))


def parse_pipeline_failures(pipeline_log: Path) -> set[str]:
    """Parse pipeline log for [FAIL] and [SKIP] markers (no .cpp produced)."""
    failed: set[str] = set()
    if not pipeline_log.exists():
        return failed
    for line in pipeline_log.read_text().splitlines():
        line = line.strip()
        if line.startswith('[FAIL]'):
            parts = line.split()
            if len(parts) >= 2:
                failed.add(Path(parts[1]).stem)
        elif line.startswith('[SKIP]') and 'no .cpp produced' in line:
            # [SKIP] mis/bound.cpp — generator error, no .cpp produced
            parts = line.split()
            if len(parts) >= 2:
                failed.add(Path(parts[1]).stem)
    return failed


# ═══════════════════════════════════════════════════════════════
# Logging
# ═══════════════════════════════════════════════════════════════

def write_failure_logs(project_dir: Path, pipeline_failed: set[str],
                       fallback_srcs: list[Path], stem_to_subdir: dict[str, str]) -> None:
    """Write pipeline_failed.txt and fallback_files.txt."""
    log_dir = project_dir / 'f2c_log'
    log_dir.mkdir(parents=True, exist_ok=True)

    if pipeline_failed:
        failed_log = log_dir / 'pipeline_failed.txt'
        with failed_log.open('w') as f:
            f.write("# Pipeline-failed files (excluded from C++ build/benchmark)\n")
            f.write(f"# Total: {len(pipeline_failed)}\n")
            for stem in sorted(pipeline_failed):
                f.write(f"#   {stem}\n")
        print(f"    {_ts()} Pipeline [FAIL]: {len(pipeline_failed)} files → {failed_log}")

    if fallback_srcs:
        fb_log = log_dir / 'fallback_files.txt'
        lines = ["# Pipeline-failed files (excluded from C++ build/benchmark)\n"]
        lines.append("# These files do NOT have valid .cpp output.\n")
        lines.append(f"# Total: {len(fallback_srcs)}\n")
        for src in sorted(fallback_srcs, key=lambda s: s.name):
            marker = " [FAIL]" if src.stem in pipeline_failed else ""
            lines.append(f"#   {src.parent.name}/{src.name}{marker}\n")
        fb_log.write_text(''.join(lines))
        print(f"    {_ts()} Fallback: {len(fallback_srcs)} files → {fb_log}")


# ═══════════════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════════════

def main() -> None:
    parser = argparse.ArgumentParser(
        description='Generic Fortran→C++ Project Preparation')
    parser.add_argument('--project', '-p', required=True,
                        help='Path to project JSON config (e.g. f2c_nastran95.json). '
                             'f2c_state.json and cpp_candidates/ are created in the '
                             'same directory.')
    parser.add_argument('--jobs', '-j', type=int, default=1,
                        help='Parallelism (passed to pipeline)')
    parser.add_argument('--init', action='store_true',
                        help='Generate fresh f2c_state.json (all stems → TODO)')
    parser.add_argument('--resume', '-r', action='store_true',
                        help='Merge with existing f2c_state.json (preserve PASS/WIP)')
    parser.add_argument('--no-state', action='store_true',
                        help='Skip f2c_state.json generation (convert only)')
    parser.add_argument('--force', '-f', action='store_true',
                        help='Re-run pipeline even if _pipeline_done sentinel exists')
    parser.add_argument('--target', '-t', action='append', default=[],
                        help='Specific subdir/stem to convert (repeatable). '
                             'If omitted, converts all.')
    parser.add_argument('--timeout', type=int, default=1800,
                        help='Pipeline timeout in seconds (default: 1800)')
    args = parser.parse_args()

    config_path = Path(args.project).resolve()
    cfg, project_dir = load_project_config(config_path)
    cpp_candidates = project_dir / 'cpp_candidates'
    source_dirs = cfg['source_dirs']

    print(f"{_ts()} Project: {project_dir}")
    print(f"{_ts()} Config:  {config_path.name} (fc={cfg['fc']}, sources={len(source_dirs)} dirs)")

    # ── Scan ──
    print(f"{_ts()} Scanning source tree ...")
    all_sources = scan_sources_for_config(cfg)
    stem_to_subdir = build_stem_map(all_sources, source_dirs)
    per_dir = {}
    for s in all_sources:
        per_dir[s.parent.name] = per_dir.get(s.parent.name, 0) + 1
    dir_summary = ', '.join(f'{k}={v}' for k, v in sorted(per_dir.items()))
    print(f"{_ts()} Found {len(all_sources)} Fortran files ({dir_summary})")

    # ── Generate f2c_state.json ──
    state_path = project_dir / STATE_FILE
    if not args.no_state:
        existing = None
        if args.resume and state_path.exists():
            existing = json.loads(state_path.read_text())
            n_pass = sum(1 for v in existing.get('stem_status', {}).values() if v == 'PASS')
            n_wip  = sum(1 for v in existing.get('stem_status', {}).values() if v == 'WIP')
            print(f"{_ts()} Merging with existing state ({n_pass} PASS, {n_wip} WIP)")

        state = generate_state(all_sources, stem_to_subdir, existing)
        n_todo = sum(1 for v in state['stem_status'].values() if v == 'TODO')
        n_pass = sum(1 for v in state['stem_status'].values() if v == 'PASS')
        n_other = len(state['stem_status']) - n_todo - n_pass

        project_dir.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, indent=2) + '\n')
        print(f"{_ts()} Written {state_path} "
              f"({n_todo} TODO, {n_pass} PASS, {n_other} other)")

    # ── Target filter ──
    if args.target:
        target_stems: set[str] = set()
        for t in args.target:
            if '/' in t:
                target_stems.add(t.split('/', 1)[1].rsplit('.', 1)[0])
            else:
                target_stems.add(t.rsplit('.', 1)[0])
        sources = [s for s in all_sources if s.stem in target_stems]
        matched = {s.stem for s in sources}
        for t in args.target:
            stem = t.split('/', 1)[1].rsplit('.', 1)[0] if '/' in t else t.rsplit('.', 1)[0]
            if stem not in matched:
                print(f"{_ts()} {_C['yellow']}[SKIP]{_C['reset']} {t} — not found in sources")
        if not sources:
            print(f"{_ts()} No matching sources found")
            return
        print(f"{_ts()} Target filter: {len(sources)} of {len(all_sources)} files selected")
    else:
        sources = all_sources

    # ── Sentinel check ──
    done_sentinel = cpp_candidates / '_pipeline_done'
    if not args.force and done_sentinel.exists():
        print(f"{_ts()} Pipeline already done — skipping (use --force to re-run)")
        print(f"{_C['green']}{_ts()} DONE{_C['reset']}")
        return

    if args.force and cpp_candidates.exists():
        print(f"{_ts()} --force: removing old cpp_candidates/ ...")
        shutil.rmtree(cpp_candidates)

    # ── Run pipeline ──
    pipeline_log = run_pipeline(sources, cpp_candidates, cfg, timeout=args.timeout)
    organize_pipeline_output(cpp_candidates, stem_to_subdir)
    done_sentinel.touch()

    # ── Parse failures ──
    pipeline_failed = parse_pipeline_failures(pipeline_log)

    # ── Mark pipeline-failed as F2C_FAIL in state ──
    if not args.no_state and pipeline_failed and state_path.exists():
        modified = False
        for stem in pipeline_failed:
            for key in list(state.get('stem_status', {}).keys()):
                if Path(key).stem == stem:
                    if state['stem_status'][key] not in ('PASS', 'F2C_FAIL'):
                        state['stem_status'][key] = 'F2C_FAIL'
                        modified = True
                    break
        if modified:
            state['updated'] = time.strftime('%Y-%m-%d %H:%M:%S')
            state_path.write_text(json.dumps(state, indent=2) + '\n')
            print(f"{_ts()} Marked {len(pipeline_failed)} pipeline-failed files as F2C_FAIL")

    categorize = []
    for src in sources:
        sub = stem_to_subdir[src.stem]
        if src.stem in pipeline_failed:
            categorize.append(src)
            continue
        cpp = cpp_candidates / sub / (src.stem + '.cpp')
        if not cpp.exists():
            categorize.append(src)

    if not args.target:
        write_failure_logs(project_dir, pipeline_failed, categorize, stem_to_subdir)

    # ── Summary ──
    n_ok = len(sources) - len(categorize)
    print(f"{_ts()} Converted: {n_ok} / {len(sources)} files have .cpp")
    if pipeline_failed:
        print(f"{_ts()}   (excluded {len(pipeline_failed)} pipeline [FAIL] files)")
    print(f"{_ts()} Fallback:  {len(categorize)} files")
    print(f"{_C['green']}{_ts()} DONE{_C['reset']}")


if __name__ == '__main__':
    main()
