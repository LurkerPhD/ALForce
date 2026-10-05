#!/usr/bin/env python3
"""isolate_stem_check.py — single-stem attribution check for a mixed F/C++ build.

Determines whether a failing benchmark deck is caused by ONE stem's .cpp, or
by background regression (reconvert / cross-stem interaction).

Method: build a copy of the project with ONLY the target stem converted to
C++ (stem_status = PASS for it, TODO for everything else), run the failing
deck against the golden baseline, and report whether the failure reproduces.

MODULE producers: a stem that DEFINES a module cannot be converted alone —
alforce's .cpp exports module variables via F2C_ABI_MODULE but produces no
Fortran .mod, so every Fortran consumer of that module fails to compile
("Cannot open module file ... .mod").  For such a stem the conversion set is
the TRANSITIVE consumer closure (consumers, their consumers, ... any depth),
so no Fortran consumer of the converted modules remains.

  * FAIL reproduces  → the stem's .cpp alone explains the failure → it is the
                       culprit; extract a minimal case around it.
  * PASS             → the stem is innocent; the failure is background
                       regression / cross-stem interaction.  Do NOT burn an
                       error-to-test / tdd cycle on it.

This is the scripted form of the "复核失败归因 — 只有目标 stem 转 cpp" section
in .github/skills/edd-error-to-test/SKILL.md.

Usage (from repo root):
  python3 .github/skills/edd-error-to-test/scripts/isolate_stem_check.py \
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
sys.path.insert(0, str(PROJECT_ROOT / 'scripts_v2'))

# The builder comes from the SEAM, not from a corpus module: the corpus is
# described by a private protocol plus its config, and the seam decides which
# implementation that lands on (see scripts_v2/edd/builder_seam.py).  Importing
# the corpus's own build script here was what made that script impossible to
# delete.
import json as _json  # noqa: E402

from edd.builder_seam import builder_for  # noqa: E402
from edd import dependency  # noqa: E402


def _consumer_closure(deps: dependency.ModuleDependencies,
                      seed: str) -> set[str]:
    """Transitive closure of *seed* plus every stem that consumes a module it
    defines (and consumers-of-consumers, ...).

    A MODULE producer converted to C++ stops emitting its Fortran ``.mod``
    (alforce's .cpp exports module variables via F2C_ABI_MODULE but produces
    no .mod), so every Fortran consumer of that module would fail to compile
    ("Cannot open module file ... .mod").  To keep the isolated build green,
    the whole consumer chain must be converted to C++ too — converted
    consumers no longer need the .mod.
    """
    out = {seed}
    stack = [seed]
    while stack:
        cur = stack.pop()
        for consumer in deps.consumers(cur):
            if consumer not in out:
                out.add(consumer)
                stack.append(consumer)
    return out


def _default_state_path(config_path: Path) -> Path:
    """target_dir/f2c_state.json for a project config."""
    cfg = json.loads(config_path.read_text())
    return PROJECT_ROOT / cfg['target_dir'] / 'f2c_state.json'


def _default_baseline(config_path: Path) -> Path:
    """target_dir/origin_release (the golden .out dir the benchmark diffs
    against).  MYSTRAN's acceptance plan captures it; NASTRAN-95 uses
    origin_release too."""
    cfg = json.loads(config_path.read_text())
    return PROJECT_ROOT / cfg['target_dir'] / 'origin_release'


_MISSING_PATTERNS = (
    (r"error: .* has no member named '([A-Za-z_][A-Za-z0-9_]*)'",
     "missing member/feature (e.g. runtime fstring/array method)"),
    (r"error: '([A-Za-z_][A-Za-z0-9_]*)' was not declared in this scope",
     "undeclared identifier — likely a missing intrinsic / runtime mapping"),
    (r"error: no matching function for call to "
     r"'[A-Za-z0-9_:<>]+::([A-Za-z_][A-Za-z0-9_]*)'",
     "missing overload / method signature in runtime"),
    (r"error: conversion from '.*' to '.*' is ambiguous",
     "ambiguous conversion — likely an ABI/type-mapping gap"),
)


def _extract_missing_features(output: str, convert: set[str],
                              cpp_candidates: Path) -> dict:
    """Parse build output for alforce missing-feature errors.

    When the isolated build fails because a converted stem uses a alforce
    feature that the runtime/emitter does not implement (e.g. ``fstring``
    has no member ``slice``), extract the failing stem + the missing C++
    symbol + the Fortran construct so the error-to-test extract skill can
    produce a minimal gap test that reproduces it.

    Returns ``{'stem': lead, 'converted': [...], 'features': [{stem, .cpp,
    symbol, kind, error}]}`` (features empty if nothing recognizable).
    """
    import re
    features = []
    for line in output.splitlines():
        if 'error:' not in line:
            continue
        m_cpp = re.search(r"(\S+\.cpp):(\d+):(\d+): error: (.*)", line)
        for pat, kind in _MISSING_PATTERNS:
            m = re.search(pat, line)
            if not m:
                continue
            symbol = m.group(1)
            cpp_path = m_cpp.group(1) if m_cpp else ''
            stem = _cpp_to_stem(cpp_path, convert)
            features.append({
                'stem': stem,
                'cpp': cpp_path,
                'symbol': symbol,
                'kind': kind,
                'error': (m_cpp.group(4) if m_cpp else line.strip())[:300],
            })
            break
    return {'features': features}


def _cpp_to_stem(cpp_path: str, convert: set[str]) -> str | None:
    """Map a generated .cpp path back to its stem key in *convert*.

    The isolated overlay generates ``<build_dir>/src_overlay/Source/.../
    <stem>.cpp``; the stem key is the ``dir/name.ext`` from f2c_state.  Match
    by basename against the convert set.
    """
    if not cpp_path:
        return None
    name = Path(cpp_path).stem
    for k in convert:
        if Path(k).stem == name:
            return k
    return None


def _conversion_set(stem: str, state_path: Path, cpp_candidates: Path,
                    statuses: dict[str, str]) -> set[str]:
    """Stems to convert to C++ for the attribution check.

    Non-producer stem → just {stem}.  A MODULE producer → the transitive
    consumer closure, because converting the producer alone breaks every
    Fortran consumer's .mod (see _consumer_closure docstring).

    Falls back to {stem} when the dependency index is unavailable (no
    parse.json under cpp_candidates).
    """
    try:
        deps = dependency.build_index(cpp_candidates, statuses,
                                      all_sources=[], stem_to_subdir={})
    except Exception:
        deps = None
    if deps is not None and deps.is_producer(stem):
        return _consumer_closure(deps, stem)
    return {stem}


def isolate_build(stem: str, state_path: Path, build_dir: Path,
                  cpp_candidates: Path, jobs: int,
                  config_path: Path) -> Path:
    """Build a project copy with *stem* (and, if it is a MODULE producer, its
    transitive consumer closure) converted to C++.

    Returns the path to the produced binary (build_dir/bin/<prog>).  The
    real f2c_state.json is never touched — a temp copy is written with the
    conversion set = PASS and everything else=TODO.

    Raises SystemExit on failure so a caller (agent / edd) sees a non-zero
    return instead of silently proceeding.
    """
    state = json.loads(state_path.read_text())
    statuses = state.get('stem_status', {})
    if stem not in statuses:
        print(f"[isolate] ERROR: stem {stem!r} not in f2c_state.json "
              f"({state_path})", file=sys.stderr)
        sys.exit(2)

    convert = _conversion_set(stem, state_path, cpp_candidates, statuses)
    if len(convert) > 1:
        print(f"[isolate] NOTE: {stem} is a MODULE producer — converting its "
              f"transitive consumer closure too ({len(convert)} stems total), "
              f"else its Fortran consumers lose the .mod and fail to compile.")

    # Temp copy: conversion set PASS (cpp), everything else TODO (.f).
    iso = {k: 'TODO' for k in statuses}
    for k in convert:
        if k in iso:
            iso[k] = 'PASS'
    state['stem_status'] = iso
    tmp_state = build_dir / '_isolate_f2c_state.json'
    build_dir.mkdir(parents=True, exist_ok=True)
    tmp_state.write_text(json.dumps(state, indent=2))

    # The corpus's OWN config, the one the caller named with --config.  This
    # used to be hardcoded to f2c_mystran.json, so an isolate check for any
    # other corpus was built with MYSTRAN's flags and target.
    cfg = _json.loads(config_path.read_text())
    cfg['_config_dir'] = str(config_path.resolve().parent)
    builder = builder_for(cfg, target_dir=build_dir.parent)
    fflags, cxxflags = builder._get_flags('release')
    ok, output = builder._build_mixed(
        build_dir, state, jobs, fflags, cxxflags,
        clean=True, incremental=False,
        cpp_candidates_dir=cpp_candidates)
    if not ok:
        missing = _extract_missing_features(output, convert, cpp_candidates)
        print(f"[isolate] build FAILED for {stem} — see output below:",
              file=sys.stderr)
        print(output[-3000:], file=sys.stderr)
        if missing:
            report = build_dir / '_isolate_failure.json'
            report.write_text(json.dumps(missing, indent=2))
            print(f"\n[isolate] {len(missing['features'])} missing alforce "
                  f"feature(s) — report written to {report}", file=sys.stderr)
            print("[isolate] → extract skill: read that report and produce a "
                  "minimal gap test for each missing feature "
                  "(e.g. gap_<feature>.f), so it FAILs on alforce "
                  "(feature unimplemented) and is a valid TDD case.",
                  file=sys.stderr)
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
                    help='Stem to keep as C++, e.g. EMG4/MITC4.f90.  If it is '
                         'a MODULE producer, its transitive consumer closure '
                         'is converted too (producer alone breaks consumers '
                         'missing the .mod).')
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

    cpp_candidates = state_path.parent / 'cpp_candidates'
    # Report the conversion set size (a MODULE producer drags its consumer
    # closure; a plain stem is just itself).
    statuses = json.loads(state_path.read_text()).get('stem_status', {})
    convert = _conversion_set(args.stem, state_path, cpp_candidates, statuses)
    scope = "single stem" if len(convert) == 1 else \
        f"{len(convert)} stems (producer + consumer closure)"
    exe = isolate_build(args.stem, state_path, build_dir,
                        cpp_candidates, args.jobs, cfg_path)
    print(f"[isolate] built: {exe}  (converted: {scope}, lead {args.stem})")

    # Re-run the plan against the golden baseline.  The corpus's own plan
    # says how it is verified; this passes the ONE binary just built as the
    # product under test, and the deck filter when the caller gave one.
    bench_cmd = [sys.executable, '-m', 'scripts_v2.edd.bench_cli',
                  str(state_path.parent),
                  '-x', str(exe), '-b', str(baseline)]
    if args.deck_dir:
        bench_cmd += ['--case', args.deck_dir]
    import subprocess
    rc = subprocess.run(bench_cmd, cwd=PROJECT_ROOT).returncode
    if not args.keep:
        shutil.rmtree(build_dir, ignore_errors=True)
    sys.exit(rc)


if __name__ == '__main__':
    main()
