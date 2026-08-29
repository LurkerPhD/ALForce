#!/usr/bin/env python3
"""isolate_stem_check.py — single-stem attribution check for a mixed F/C++ build.

Determines whether a failing benchmark deck is caused by ONE stem's .cpp, or
by background regression (reconvert / cross-stem interaction).

Method: build a copy of the project with ONLY the target stem converted to
C++ (stem_status = PASS for it, TODO for everything else), run the failing
deck against the golden baseline, and report whether the failure reproduces.

  * FAIL reproduces  → the stem's .cpp alone explains the failure → it is the
                       culprit; extract a minimal case around it.
  * PASS             → the stem is innocent; the failure is background
                       regression / cross-stem interaction.  Do NOT burn an
                       error-to-test / tdd cycle on it.

This is the scripted form of the "复核失败归因 — 只有目标 stem 转 cpp" section
in .github/skills/edd-error-to-test/SKILL.md.

Usage (from repo root):
  python3 .github/skills/mystran-build/scripts/isolate_stem_check.py \
      --stem EMG4/MITC4.f90 \
      --deck-dir vic/7/S30 \
      --config f2c_mystran.json \
      --build-dir build_mystran/isolate_check \
      --baseline build_mystran/origin_release \
      --jobs 24
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / '.github' / 'skills' / 'mystran-build' / 'scripts'))
sys.path.insert(0, str(PROJECT_ROOT / '.github' / 'skills' / 'mystran-benchmark' / 'scripts'))

import build_mystran  # noqa: E402
from benchmark_mystran import main as bench_main  # noqa: E402


def _default_state_path(config_path: Path) -> Path:
    """target_dir/f2c_state.json for a project config."""
    cfg = json.loads(config_path.read_text())
    return PROJECT_ROOT / cfg['target_dir'] / 'f2c_state.json'


def _default_baseline(config_path: Path) -> Path:
    """target_dir/origin_release (the golden .out dir the benchmark diffs
    against).  MYSTRAN's benchmark.py generates it; NASTRAN-95 uses
    origin_release too."""
    cfg = json.loads(config_path.read_text())
    return PROJECT_ROOT / cfg['target_dir'] / 'origin_release'


def isolate_build(stem: str, state_path: Path, build_dir: Path,
                  cpp_candidates: Path, jobs: int) -> Path:
    """Build a project copy with ONLY *stem* converted to C++.

    Returns the path to the produced binary (build_dir/bin/<prog>).  The
    real f2c_state.json is never touched — a temp copy is written with
    stem=PASS and everything else=TODO.

    Raises SystemExit on failure so a caller (agent / edd) sees a non-zero
    return instead of silently proceeding.
    """
    state = json.loads(state_path.read_text())
    statuses = state.get('stem_status', {})
    if stem not in statuses:
        print(f"[isolate] ERROR: stem {stem!r} not in f2c_state.json "
              f"({state_path})", file=sys.stderr)
        sys.exit(2)

    # Temp copy: only the target stem PASS (cpp), everything else TODO (.f).
    iso = {k: 'TODO' for k in statuses}
    iso[stem] = 'PASS'
    state['stem_status'] = iso
    tmp_state = build_dir / '_isolate_f2c_state.json'
    build_dir.mkdir(parents=True, exist_ok=True)
    tmp_state.write_text(json.dumps(state, indent=2))

    fflags, cxxflags = build_mystran._get_flags('release')
    ok, output = build_mystran._build_mixed(
        build_dir, state, jobs, fflags, cxxflags,
        clean=True, incremental=False,
        cpp_candidates_dir=cpp_candidates)
    if not ok:
        print(f"[isolate] build FAILED for {stem} — see output below:",
              file=sys.stderr)
        print(output[-3000:], file=sys.stderr)
        sys.exit(3)

    # The binary lands in build_dir/bin/<prog> (build_mystran) or the
    # overlay Binaries/ dir; prefer the former.
    bin_dir = build_dir / 'bin'
    candidates = list(bin_dir.glob('*')) if bin_dir.exists() else []
    candidates += list((build_dir / 'src_overlay' / 'Binaries').glob('*'))
    exe = next((c for c in candidates
                if c.is_file() and c.name not in ('lib', '.gitkeep')), None)
    if exe is None:
        print(f"[isolate] binary not found under {build_dir}/bin or "
              f"{build_dir}/src_overlay/Binaries", file=sys.stderr)
        sys.exit(4)
    return exe


def main() -> None:
    ap = argparse.ArgumentParser(
        description='Single-stem attribution check (only one stem as C++).')
    ap.add_argument('--stem', required=True,
                    help='Stem to keep as C++, e.g. EMG4/MITC4.f90')
    ap.add_argument('--config', '-c', default='f2c_mystran.json',
                    help='Project config JSON (default f2c_mystran.json)')
    ap.add_argument('--build-dir', '-b', default=None,
                    help='Build dir for the isolated copy (default '
                         '<target_dir>/isolate_<stem basename>)')
    ap.add_argument('--baseline', default=None,
                    help='Golden dir (default <target_dir>/origin_release)')
    ap.add_argument('--deck-dir', '-d', default=None,
                    help='Only run decks under this decks/ subdir '
                         '(default: run all, report the failing ones)')
    ap.add_argument('--jobs', '-j', type=int, default=24)
    ap.add_argument('--keep', action='store_true',
                    help='Keep the temp f2c_state copy / build dir on success')
    args = ap.parse_args()

    cfg_path = PROJECT_ROOT / args.config
    state_path = _default_state_path(cfg_path)
    baseline = Path(args.baseline) if args.baseline else \
        _default_baseline(cfg_path)
    build_dir = Path(args.build_dir) if args.build_dir else \
        (state_path.parent / f"isolate_{Path(args.stem).stem}")

    print(f"[isolate] stem: {args.stem}")
    print(f"[isolate] state: {state_path}  (temp copy, real file untouched)")
    print(f"[isolate] build dir: {build_dir}")
    print(f"[isolate] baseline (golden): {baseline}")

    exe = isolate_build(args.stem, state_path, build_dir,
                        state_path.parent / 'cpp_candidates', args.jobs)
    print(f"[isolate] built: {exe}  (only {args.stem} as C++)")

    # Re-run the benchmark against the golden baseline.
    bench_argv = [sys.executable,
                  str(PROJECT_ROOT / '.github' / 'skills' /
                      'mystran-benchmark' / 'scripts' / 'benchmark_mystran.py'),
                  '-x', str(exe), '-b', str(baseline), '-k']
    if args.deck_dir:
        bench_argv += ['-d', args.deck_dir]
    import subprocess
    rc = subprocess.run(bench_argv, cwd=PROJECT_ROOT).returncode
    if not args.keep:
        shutil.rmtree(build_dir, ignore_errors=True)
    sys.exit(rc)


if __name__ == '__main__':
    main()
