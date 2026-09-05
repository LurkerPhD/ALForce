#!/usr/bin/env python3
"""Efficiency minimal-repro test runner.

For each tests/perf/*.f case:
  1. gfortran -O2 compile + run  → fort wall time
  2. deepf2c convert + g++ -O2 compile + run → cpp wall time
  3. ratio = cpp/fort (min of R runs each).  FAIL if ratio > threshold.

Threshold is per-case overridable: a `C PERF_RATIO <x>` header comment sets
that case's limit (default from --max-ratio, default 1.1).  The whole suite
is meant to be driven like the correctness gap_*.f edd loop: add a perf
repro, fix src/, re-run this until green.

Usage:
  python3 scripts_v2/test_perf.py [--max-ratio 1.1] [--runs 5] [name_filter]
"""
import argparse, pathlib, shutil, subprocess, sys, tempfile, time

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


def parse_case_ratio(src: pathlib.Path) -> float | None:
    """Read an optional `C PERF_RATIO <x>` header override."""
    try:
        for line in src.read_text().splitlines()[:20]:
            up = line.upper()
            if 'PERF_RATIO' in up:
                for tok in line.split():
                    if tok.replace('.', '', 1).isdigit():
                        return float(tok)
    except OSError:
        pass
    return None


def parse_xfail(src: pathlib.Path) -> bool:
    """True if the case header carries `C PERF_XFAIL` — the case is a
    registered-known-slow repro (drives a fix) but does NOT fail the suite
    until the marker is removed.  Removing PERF_XFAIL turns it into a hard
    ratio gate, so a case only leaves XFAIL when it passes its ratio."""
    try:
        for line in src.read_text().splitlines()[:20]:
            if 'PERF_XFAIL' in line.upper():
                return True
    except OSError:
        pass
    return False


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


def run_abab(fort_cmd, cpp_cmd, cwd, pairs=3, want_cycles=False,
             pin=None):
    """Alternate fort/cpp `pairs` times (ABAB) to cancel system drift.

    Returns ``(fort_ms, cpp_ms, fort_cycles, cpp_cycles)`` — the min true
    wall ms (bare runs) and, when *want_cycles* and perf is available, the
    min cycle count per binary.  *pin* (cpu index) prefixes each run with
    ``taskset -c N``.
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
            c = run_cycles(full, cwd) if want_cycles else None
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
    name = src.stem
    res = {'name': name, 'src': src}
    override = parse_case_ratio(src)
    limit = override if override is not None else args.max_ratio
    res['xfail'] = parse_xfail(src)

    # work_tmp/ may be absent after a regression run that purged build dirs.
    (ROOT / 'work_tmp').mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'work_tmp')) as td:
        td = pathlib.Path(td)
        # ── Fortran compile+run ──
        r = subprocess.run(['gfortran', *FFLAGS, '-o', str(td/'fort_exe'), str(src)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode != 0:
            res.update(status='FORT_BUILD_FAIL', limit=limit); return res

        # ── deepf2c convert ──
        out = td / 'out'; out.mkdir()
        r = subprocess.run(['python3', str(ROOT/'scripts_v2/run_pipeline.py'),
                            str(src), '--work-dir', str(td/'work'),
                            '--output-dir', str(out), '--force', '--fc', 'gfortran',
                            '--fno-automatic'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cpp = out / f'{name}.cpp'
        if r.returncode != 0 or not cpp.exists():
            res.update(status='CONVERT_FAIL', limit=limit); return res

        # ── C++ compile ──
        incs = ['-I', str(out), '-I', str(SRC_RUNTIME), '-I', str(SRC_RUNTIME/'runtime')]
        r = subprocess.run(['g++', *CXXFLAGS, *incs, '-o', str(td/'cpp_exe'), str(cpp)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode != 0:
            res.update(status='CPP_BUILD_FAIL', limit=limit); return res

        # ── ABAB timing: alternate fort/cpp to cancel drift ──
        pairs = max(1, args.runs // 2)
        want_cycles = (args.metric == 'cycles')
        fort_t, cpp_t, fort_c, cpp_c = run_abab(
            [str(td/'fort_exe')], [str(td/'cpp_exe')], td, pairs,
            want_cycles=want_cycles, pin=args.pin)
        if fort_t is None or cpp_t is None:
            res.update(status='RUN_FAIL', limit=limit); return res

        # Verdict metric: cycle ratio when requested and both cycle counts
        # were captured; otherwise the wall ratio.  cycles unavailable only
        # when perf is missing (metric degrades to wall).
        metric_ratio = None
        if want_cycles and fort_c != float('inf') and cpp_c != float('inf'):
            metric_ratio = cpp_c / fort_c
        ratio = metric_ratio if metric_ratio is not None else cpp_t / fort_t
        res.update(status='OK', fort_t=fort_t, cpp_t=cpp_t,
                   ratio=ratio, limit=limit,
                   fort_c=fort_c, cpp_c=cpp_c,
                   metric='cycles' if metric_ratio is not None else 'wall')
        return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--max-ratio', type=float, default=1.1,
                    help='default FAIL threshold cpp/fort (per-case override via C PERF_RATIO)')
    ap.add_argument('--runs', type=int, default=5, help='timing runs per binary')
    ap.add_argument('--metric', choices=['wall', 'cycles'], default='wall',
                    help='verdict metric: wall ms ratio (primary — run on an '
                         'idle machine for the real user-perceived ratio), or '
                         'CPU-cycle ratio (load/frequency-immune cross-check '
                         'of compute-work parity; falls back to wall without perf)')
    ap.add_argument('--pin', type=int, default=None,
                    help='pin each run to CPU N via taskset (isolate from scheduler)')
    ap.add_argument('filter', nargs='?', default='', help='substring filter on case name')
    args = ap.parse_args()
    if args.metric == 'cycles' and not _perf_available():
        print('perf not found — falling back to wall-time metric')
        args.metric = 'wall'

    cases = sorted(PERF_DIR.glob('*.f'))
    cases = [c for c in cases if args.filter in c.stem]
    if not cases:
        print(f'No perf cases in {PERF_DIR}'); sys.exit(1)

    results = []
    for c in cases:
        results.append(one_case(c, args))

    metric_note = ' (cycle ratio)' if args.metric == 'cycles' else ''
    print(f"{'case':<38}{'status':<14}{'fort_ms':>9}{'cpp_ms':>9}{'ratio':>7}  verdict{metric_note}")
    print('-' * 90)
    n_fail = 0
    n_xfail = 0
    for r in results:
        if r['status'] == 'OK':
            ratio_s = f"{r['ratio']:.2f}"
            if r.get('xfail'):
                verdict = 'XFAIL' if r['ratio'] > r['limit'] else 'XPASS'
                if r['ratio'] > r['limit']: n_xfail += 1
                else: n_fail += 1  # XPASS: marker should be removed
                print(f"{r['name']:<38}{'OK':<14}{r['fort_t']:>9.1f}{r['cpp_t']:>9.1f}{ratio_s:>7}  {verdict} (limit {r['limit']})")
            else:
                verdict = 'PASS' if r['ratio'] <= r['limit'] else 'FAIL'
                if verdict == 'FAIL': n_fail += 1
                print(f"{r['name']:<38}{'OK':<14}{r['fort_t']:>9.1f}{r['cpp_t']:>9.1f}{ratio_s:>7}  {verdict} (limit {r['limit']})")
        else:
            print(f"{r['name']:<38}{r['status']:<14}{'-':>9}{'-':>9}{'-':>7}")
            n_fail += 1
    print('-' * 90)
    print(f"{len(results)} cases, {n_fail} FAIL, {n_xfail} XFAIL"
          + ("  (cycles: " + args.metric + ")" if args.metric == 'cycles' else ''))
    sys.exit(1 if n_fail else 0)


if __name__ == '__main__':
    main()
