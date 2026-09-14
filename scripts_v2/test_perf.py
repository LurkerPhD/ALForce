#!/usr/bin/env python3
"""Efficiency minimal-repro test runner.

For each tests/perf/*.f case:
  1. gfortran -O2 compile + run  → fort wall time
  2. deepf2c convert + g++ -O2 compile + run → cpp wall time
  3. report wall ratio (cpp/fort) AND cycle ratio (perf stat cycles:u).

Verdict gate: a single global PASS threshold, ``--max-ratio`` (default
``inf`` = show status only, never blocks).  When a finite threshold is
given, a case FAILs iff min(wall_ratio, cyc_ratio) > threshold — the
smaller of the two is the load-immune "best" estimate of the true ratio.
The table always shows BOTH ratios as ``wall|cyc``.  Cycle is absent
(shown ``-``) only when perf is unavailable; the verdict then degrades to
the wall ratio.  There are no per-case overrides: the ``C PERF_RATIO`` /
``C PERF_XFAIL`` header comments are documentation only.

Usage:
  python3 scripts_v2/test_perf.py               # status only (never blocks)
  python3 scripts_v2/test_perf.py --max-ratio 1.1   # gate at 1.1
  python3 scripts_v2/test_perf.py --runs 5 [name_filter]
"""
import argparse
import math
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
PERF_DIR = ROOT / 'tests' / 'perf'
SRC_RUNTIME = ROOT / 'src'

# Release flags, mirroring the NASTRAN all-C++ build (build_nastran95.py).
FFLAGS = ('-O2 -w -fno-range-check -fno-automatic -fcray-pointer '
          '-finit-local-zero -fallow-argument-mismatch -fallow-invalid-boz '
          '-fno-tree-copy-prop -fno-tree-dominator-opts -fno-tree-dse '
          '-fno-tree-fre -fno-code-hoisting -fno-tree-pre').split()
# -fno-tree-loop-distribute-patterns: g++ turns runtime-bounded zero loops
# into memset calls (gfortran inlines).  Keep perf cases on the same C++
# flags as the NASTRAN release build (build_nastran95.py).
CXXFLAGS = ('-std=c++17 -O2 -fcf-protection=none -fno-strict-aliasing '
            '-fno-tree-loop-distribute-patterns -w').split()

# Code-generation flags: each must be applied to the CONVERSION as well, or
# the generated C++ is built under different semantics than the reference it
# is compared against (a local array declaration initializes storage under
# -finit-local-zero and does not otherwise).  Derived from FFLAGS above --
# the single authority -- rather than hand-listed, so the two cannot drift.
CODEGEN_FLAG_MAP = (
    ('-fno-automatic', '--fno-automatic'),
    ('-finit-local-zero', '--finit-local-zero'),
)
CONVERT_FLAGS = [pipeline for fortran, pipeline in CODEGEN_FLAG_MAP
                 if fortran in FFLAGS]


# perf stat availability probe (cached).  perf may be absent (containers) —
# the cycle metric then degrades to wall.  CPU cycles count the binary's own
# retired instructions regardless of core frequency or competing load, so the
# cpp/fort cycle ratio is the load-immune "compute-work" ratio; wall time is
# contaminated by frequency scaling and other processes stealing the core.
_PERF_OK = None


def _perf_available() -> bool:
    global _PERF_OK
    if _PERF_OK is None:
        _PERF_OK = shutil.which('perf') is not None
    return _PERF_OK


def run_wall(cmd, cwd):
    """Run one binary (bare) and return true wall ms (no perf overhead)."""
    t0 = time.perf_counter()
    r = subprocess.run(cmd, cwd=cwd, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
    if r.returncode != 0:
        return None
    return (time.perf_counter() - t0) * 1000.0


def run_cycles(cmd, cwd):
    """Run one binary under perf stat; return its user-space cycle count.

    Returns None when perf is unavailable or the run failed.  The cycle count
    measures the binary's own retired instructions — independent of core
    frequency and of other processes competing for the core — so the
    cpp/fort cycle ratio is the load-immune compute-work ratio.
    """
    if not _perf_available():
        return None
    r = subprocess.run(['perf', 'stat', '-e', 'cycles:u', '-x', ' ', *cmd],
                       cwd=cwd, stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        return None
    # perf stat -x ' ' emits one line per counter: "<count>  cycles:u"
    for line in (r.stderr or '').splitlines():
        if 'cycles:u' in line and not line.startswith('#'):
            parts = line.split()
            if parts and parts[0].strip().isdigit():
                return int(parts[0])
    return None


def run_abab(fort_cmd, cpp_cmd, cwd, pairs=3, pin=None):
    """Alternate fort/cpp `pairs` times (ABAB) to cancel system drift.

    Returns ``(fort_ms, cpp_ms, fort_cycles, cpp_cycles)`` — the min true
    wall ms (bare runs) and the min cycle count per binary (perf run).  Both
    metrics are always collected so the report can show wall AND cycle
    ratios side by side.  *pin* (cpu index) prefixes each run with
    ``taskset -c N``.  Cycle counts stay ``inf`` when perf is unavailable.
    """
    fort_ms = cpp_ms = float('inf')
    fort_c = cpp_c = float('inf')
    for i in range(pairs):
        # flip order each pair to cancel warmup/drift bias
        order = (fort_cmd, cpp_cmd) if i % 2 == 0 else (cpp_cmd, fort_cmd)
        for cmd in order:
            full = list(cmd)
            if pin is not None:
                full = ['taskset', '-c', str(pin), *full]
            # True wall on the bare binary (perf adds ~20ms launch overhead).
            w = run_wall(full, cwd)
            if w is None:
                return None, None, None, None
            c = run_cycles(full, cwd)
            if cmd is fort_cmd:
                if w < fort_ms:
                    fort_ms = w
                if c is not None and c < fort_c:
                    fort_c = c
            else:
                if w < cpp_ms:
                    cpp_ms = w
                if c is not None and c < cpp_c:
                    cpp_c = c
    return fort_ms, cpp_ms, fort_c, cpp_c


def one_case(src: pathlib.Path, args) -> dict:
    """Compile+time one case.  Returns a flat result dict:
    ``verdict`` is PASS/FAIL on success (or FORT_BUILD_FAIL/CONVERT_FAIL/
    CPP_BUILD_FAIL/RUN_FAIL on failure).  ``ok`` is True only for a PASS.
    ``wall_ratio`` and ``cyc_ratio`` are both populated on success; ``ratio``
    is the verdict ratio = min(wall, cyc) [wall when cycle absent].
    """
    name = src.stem
    res = {'name': name, 'src': src, 'ok': False}
    limit = args.max_ratio
    gate = not math.isinf(limit)

    # work_tmp/ may be absent after a regression run that purged build dirs.
    (ROOT / 'work_tmp').mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'work_tmp')) as td:
        td = pathlib.Path(td)
        # ── Fortran compile+run ──
        r = subprocess.run(['gfortran', *FFLAGS, '-o', str(td/'fort_exe'), str(src)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode != 0:
            res.update(verdict='FORT_BUILD_FAIL', limit=limit)
            return res

        # ── deepf2c convert ──
        out = td / 'out'
        out.mkdir()
        r = subprocess.run(['python3', str(ROOT/'scripts_v2/run_pipeline.py'),
                            str(src), '--work-dir', str(td/'work'),
                            '--output-dir', str(out), '--force', '--fc', 'gfortran',
                            *CONVERT_FLAGS],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cpp = out / f'{name}.cpp'
        if r.returncode != 0 or not cpp.exists():
            res.update(verdict='CONVERT_FAIL', limit=limit)
            return res

        # ── C++ compile ──
        incs = ['-I', str(out), '-I', str(SRC_RUNTIME), '-I', str(SRC_RUNTIME/'runtime')]
        r = subprocess.run(['g++', *CXXFLAGS, *incs, '-o', str(td/'cpp_exe'), str(cpp)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode != 0:
            res.update(verdict='CPP_BUILD_FAIL', limit=limit)
            return res

        # ── ABAB timing: alternate fort/cpp to cancel drift ──
        pairs = max(1, args.runs // 2)
        fort_t, cpp_t, fort_c, cpp_c = run_abab(
            [str(td/'fort_exe')], [str(td/'cpp_exe')], td, pairs,
            pin=args.pin)
        if fort_t is None or cpp_t is None:
            res.update(verdict='RUN_FAIL', limit=limit)
            return res

        # Ratios: wall always; cycle only when both counts captured.
        wall_ratio = cpp_t / fort_t
        cyc_ratio = None
        if fort_c != float('inf') and cpp_c != float('inf'):
            cyc_ratio = cpp_c / fort_c
        # Verdict ratio = min(wall, cyc); cycle absent → wall.
        ratio = (min(wall_ratio, cyc_ratio) if cyc_ratio is not None
                 else wall_ratio)
        verdict = 'PASS' if not gate or ratio <= limit else 'FAIL'
        ok = verdict == 'PASS'
        res.update(verdict=verdict, ok=ok, gate=gate, limit=limit,
                   fort_t=fort_t, cpp_t=cpp_t, wall_ratio=wall_ratio,
                   cyc_ratio=cyc_ratio, ratio=ratio,
                   fort_c=fort_c, cpp_c=cpp_c)
        return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--max-ratio', type=float, default=float('inf'),
                    help='PASS threshold cpp/fort.  Default inf = show status '
                         'only (never blocks).  A finite value (e.g. 1.1) gates '
                         'each case: FAIL iff min(wall, cycle) ratio > it.')
    ap.add_argument('--runs', type=int, default=5, help='timing runs per binary')
    ap.add_argument('--pin', type=int, default=None,
                    help='pin each run to CPU N via taskset (isolate from scheduler)')
    ap.add_argument('filter', nargs='?', default='', help='substring filter on case name')
    args = ap.parse_args()

    if math.isinf(args.max_ratio):
        gate_note = 'status only (no threshold)'
    else:
        gate_note = f'gate min(wall,cyc) <= {args.max_ratio:g}'
    if not _perf_available():
        print('perf not found — cycle column will be "-" and verdict uses wall')
    cases = sorted(PERF_DIR.glob('*.f'))
    cases = [c for c in cases if args.filter in c.stem]
    if not cases:
        print(f'No perf cases in {PERF_DIR}')
        sys.exit(1)

    results = []
    for c in cases:
        results.append(one_case(c, args))

    hdr = (f"{'case':<28}{'fort_ms':>8}{'cpp_ms':>8}"
           f"  {'wall|cyc':>14}  {'verdict':<9}")
    print(hdr)
    print('-' * len(hdr))
    n_fail = 0
    for r in results:
        name = r['name']
        if 'wall_ratio' not in r:
            # Build / convert / run failure — verdict column carries it.
            print(f"{name:<28}{'-':>8}{'-':>8}  {'-':>14}  {r['verdict']:<9}")
            n_fail += 1
            continue
        wr = f"{r['wall_ratio']:.2f}"
        cr = f"{r['cyc_ratio']:.2f}" if r['cyc_ratio'] is not None else '-'
        # Both ratios, wall|cycle, so a borderline case's two metrics are
        # both visible (the verdict compares min(wall, cyc) to the gate).
        ratio_s = f"{wr}|{cr}"
        if r['verdict'] == 'FAIL':
            n_fail += 1
        print(f"{name:<28}{r['fort_t']:>8.1f}{r['cpp_t']:>8.1f}"
              f"  {ratio_s:>14}  {r['verdict']:<9}")
    print('-' * len(hdr))
    print(f"{len(results)} cases, {n_fail} FAIL   ({gate_note})")
    sys.exit(1 if n_fail else 0)


if __name__ == '__main__':
    main()
