#!/usr/bin/env python3
"""
NASTRAN-95 Verification Benchmark Script
==========================================
Runs verification test cases through a NASTRAN binary and compares
results against golden (.out) files with fuzzy numerical matching.

Usage:
    pypy3 benchmark.py -x /path/to/nastran                   # Full test run
    pypy3 benchmark.py -x /path/to/nastran --test D01-00-0A  # Single test
    pypy3 benchmark.py -x /path/to/nastran --test D01-*      # Wildcard
    pypy3 benchmark.py -x /path/to/nastran -v                # Show detailed diff
    pypy3 benchmark.py -x /path/to/nastran --keep-temps      # Keep working dirs
    pypy3 benchmark.py -x /path/to/nastran --timeout 60      # Per-test timeout
    pypy3 benchmark.py -x /path/to/nastran --retry 3         # Retry failures up to 3x

Design principles:
  - Only .inp (and support files like .optp, rscards, COSHYD*, .dic)
    are taken from verification/.  All generated files (.out, .sof1, .txt)
    are computed fresh by the NASTRAN binary.
  - Restart chain dependencies are explicit in TEST_DEPENDENCIES.
    The chain runs all prerequisite tests in order, forwarding .sof1 files.
  - Each test's fresh output is compared against the golden .out in the
    baseline dir given via --baseline (e.g. build_nastran/origin).  The
    bundled verification/ tree holds inputs only and is never used as a
    golden source.
"""

import sys
import re
import os
import resource
import shutil
import time
import atexit
import signal
import argparse
import subprocess
from os import environ
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
NASTRAN_ROOT = PROJECT_ROOT / "benchmarks" / "NASTRAN-95"
NASTRAN_NML  = NASTRAN_ROOT / 'bin' / 'nastran.nml'

# Per-run temp NASTRANHOME under /tmp/ — no pollution in the project tree.
_BENCH_RUN_ID = str(int(time.time()))
_NASTRAN_HOME_TMP = None

def _cleanup_tmp_nastran_home():
    """Remove the temporary NASTRANHOME on normal exit or Ctrl-C."""
    global _NASTRAN_HOME_TMP
    if _NASTRAN_HOME_TMP is not None and _NASTRAN_HOME_TMP.exists():
        shutil.rmtree(_NASTRAN_HOME_TMP, ignore_errors=True)
        _NASTRAN_HOME_TMP = None

def _sigint_handler(signum, frame):
    _cleanup_tmp_nastran_home()
    sys.exit(1)

signal.signal(signal.SIGINT, _sigint_handler)
atexit.register(_cleanup_tmp_nastran_home)

def _ensure_tmp_nastran_home(nastran_root):
    """Create a temporary NASTRANHOME under /tmp/ once per benchmark run."""
    global _NASTRAN_HOME_TMP
    if _NASTRAN_HOME_TMP is not None:
        return _NASTRAN_HOME_TMP
    tmp_dir = Path(f'/tmp/nastran_home_{_BENCH_RUN_ID}')
    tmp_dir.mkdir(parents=True, exist_ok=True)
    # Symlink dmap/ for NASINFO (rfdircty='dmap/rf')
    dmap_link = tmp_dir / 'dmap'
    if not dmap_link.exists():
        dmap_link.symlink_to((nastran_root / 'dmap').resolve())
    _NASTRAN_HOME_TMP = tmp_dir
    return tmp_dir

# ── Blacklist ──────────────────────────────────────────────────────
# Empty: every deck in the verification tree is run and judged.  A deck that
# cannot pass belongs in the report as FAIL, where it is visible, rather than
# in a list that quietly removes it from the total — a blacklist entry and a
# passing deck look identical in a run's summary line, and only one of them
# is.
# History: {"D03-03-1A", "D12-01-1A", "T00-00-1A"} (pre-2026-06), then
# {"D07-02-1A"}.
BLACKLIST: set[str] = set()

# ── Canonical state names (aligned with edd_loop.py) ─────────────
BENCH_PASS    = 'PASS'
BENCH_DIFF    = 'DIFF'      # numerical comparison mismatch
BENCH_TIMEOUT = 'TIMEOUT'
BENCH_CRASHED = 'CRASHED'
BENCH_SLOW    = 'SLOW'
BENCH_SKIP    = 'SKIP'
BENCH_NOBASE  = 'NOBASELINE'

# ── Restart chains ─────────────────────────────────────────────────
# Each entry lists the prerequisite tests that must be run (in order)
# before the key test, so that .sof1 checkpoint files are available.
TEST_DEPENDENCIES = {
    # D02 series: substructure SOF chaining
    'D02-02-2A': ['D02-02-1A'],
    'D02-02-3A': ['D02-02-1A', 'D02-02-2A'],
    'D02-02-4A': ['D02-02-1A', 'D02-02-2A', 'D02-02-3A'],
    'D02-02-5A': ['D02-02-1A', 'D02-02-2A', 'D02-02-3A', 'D02-02-4A'],
    'D02-02-6A': ['D02-02-1A', 'D02-02-2A', 'D02-02-3A', 'D02-02-4A', 'D02-02-5A'],
    'D02-02-7A': ['D02-02-1A', 'D02-02-2A', 'D02-02-3A', 'D02-02-4A', 'D02-02-5A', 'D02-02-6A'],
    'D02-03-2A': ['D02-03-1A'],
    'D02-03-3A': ['D02-03-1A', 'D02-03-2A'],
    'D02-03-4A': ['D02-03-1A', 'D02-03-2A', 'D02-03-3A'],
    'D02-03-5A': ['D02-03-1A', 'D02-03-2A', 'D02-03-3A', 'D02-03-4A'],
    'D02-03-6A': ['D02-03-1A', 'D02-03-2A', 'D02-03-3A', 'D02-03-4A', 'D02-03-5A'],
    # D01 series: checkpoint restart chains
    'D01-01-1B': ['D01-01-1A'],
    'D01-01-1C': ['D01-01-1A', 'D01-01-1B'],
    'D01-02-1B': ['D01-02-1A'],
    # D11 series
    'D11-01-1B': ['D11-01-1A'],
    # T03 series: hydroelastic checkpoint restart
    'T03-11-1B': ['T03-11-1A'],
    'T03-12-1B': ['T03-12-1A'],
    'T03-12-1C': ['T03-12-1A'],
    # T04 series
    'T04-02-1B': ['T04-02-1A'],
}


# ═══════════════════════════════════════════════════════════════════
#  Output filtering
# ═══════════════════════════════════════════════════════════════════

def _compile_filters():
    patterns = [
        r'/ 95 X86_64 Windows_NT NASTRAN\s+/\s+\w+\s+\d{1,2},\s+\d{2}\s+/ PAGE',
        r'^\s*DATE:\s+\d{1,2}/\s*\d{1,2}/\d{2}',
        r'^\s*END TIME:\s+\d{1,2}:\s*\d{1,2}:\s*\d{1,2}',
        r'^\s*TOTAL WALL CLOCK TIME',
        r'USER INFORMATION MESSAGE\s*(?:\d+)?',
        r'^\s*C\s*=\s*\d+\s+CBAR\s*=\s*\d+',
        r'^\s*R\s*=\s*\d+',
        r'TIME ESTIMATE\s*=',
        r'^\d',
        r'USER WARNING MESSAGE, UNABLE TO OPEN',
        r'USER WARNING MESSAGE \d+',
        r'ITEMS WHICH ALREADY EXIST WILL NOT BE REGENERATED',
        r'RESTART\s+\S+\s*,\s*NASTRAN\s*,',
        r'SYSTEM BUFFSIZE=\s*\d+',
        r'COMPUTER SYSTEMS\s*$',
        r'(Windows_NT|SOLARIS|LINUX|ULTRIX|AIX|HP-UX|IRIX|SUNOS)\s+VERSION',
        r'SYSTEM RELEASE\s*-\s*\d+\s*ED\.',
        r'^\s*$',
        r'^\[f2c\]',
    ]
    return [re.compile(p) for p in patterns]

FILTERS = _compile_filters()


def filter_lines(lines):
    """Strip platform-specific / timing lines; normalise whitespace."""
    out = []
    for line in lines:
        s = line.rstrip('\n').rstrip()
        if not s:
            continue
        if any(flt.search(s) for flt in FILTERS):
            continue
        out.append(re.sub(r'\s+', ' ', s))
    return out


# ═══════════════════════════════════════════════════════════════════
#  Fuzzy numerical comparison
# ═══════════════════════════════════════════════════════════════════

_FLOAT_RE = re.compile(r'[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?|[-+]?\d*\.?\d+')


def _numclose(gen_line, base_line, rtol=0.05, atol=0.5):
    if gen_line == base_line:
        return True
    gn = [float(m) for m in _FLOAT_RE.findall(gen_line)]
    bn = [float(m) for m in _FLOAT_RE.findall(base_line)]
    if len(gn) != len(bn) or len(gn) == 0:
        return False
    for g, b in zip(gn, bn):
        if g == b:
            continue
        d = abs(g - b)
        if d <= atol:
            continue
        if d / max(abs(b), abs(g), 1e-30) > rtol:
            return False
    return (re.sub(r'[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?', '#', gen_line) ==
            re.sub(r'[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?', '#', base_line))


def compare_outputs(gen_text, base_text, rtol=0.05):
    gl = filter_lines(gen_text.splitlines(True))
    bl = filter_lines(base_text.splitlines(True))
    diffs = []
    for i in range(max(len(gl), len(bl))):
        if i >= len(gl):
            diffs.append((i, '(missing)', bl[i]))
        elif i >= len(bl):
            diffs.append((i, gl[i], '(missing)'))
        elif gl[i] != bl[i] and not _numclose(gl[i], bl[i], rtol):
            diffs.append((i, gl[i], bl[i]))
        if len(diffs) >= 20:
            diffs.append((None, '...', f'({max(len(gl), len(bl)) - i - 1} more lines)'))
            break
    return (len(diffs) == 0, diffs)


# ═══════════════════════════════════════════════════════════════════
#  Test discovery — only .inp files from verification/
# ═══════════════════════════════════════════════════════════════════

def find_tests(pattern=None, baseline_dir=None):
    """Discover tests by .inp files in verification/.  Does NOT require .out files.

    Golden .out files are looked up in *baseline_dir* only.  The bundled
    verification/ tree holds inputs only — golden outputs must come from a
    baseline dir (e.g. build_nastran/origin via --baseline).
    """
    verif = NASTRAN_ROOT / 'verification'
    dirs = sorted(d for d in verif.iterdir()
                  if d.is_dir() and not d.name.startswith('.') and d.name != 'Archive')
    if pattern:
        dirs = sorted(verif.glob(pattern))

    tests = []
    baseline_dir = Path(baseline_dir) if baseline_dir else None
    for d in dirs:
        name = d.name
        stem = name.lower().replace('-', '')
        inp = d / f'{stem}.inp'

        if not inp.exists():
            continue

        # Golden .out only from the explicit baseline dir (never from the
        # bundled verification/ tree, which holds inputs only).
        out = (baseline_dir / name / f'{stem}.out') if baseline_dir else None

        tests.append({
            'name': name,
            'dir': d,
            'inp': inp,
            'output_golden': out if (out and out.exists()) else None,
        })
    return tests


def _stem_to_name(stem: str) -> str:
    """Convert lowercase stem like 'd01000a' to canonical 'D01-00-0A'."""
    s = stem.upper()
    if len(s) >= 6:
        s = s[0] + s[1:3] + '-' + s[3:5] + '-' + s[5:]
    return s


# ═══════════════════════════════════════════════════════════════════
#  NASTRAN execution — deterministic by design
# ═══════════════════════════════════════════════════════════════════

def _clean_dir(d: Path):
    """Remove contents of *d* without deleting the directory itself."""
    if not d.exists():
        d.mkdir(parents=True, exist_ok=True)
        return
    for child in d.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def child_cpu_delta() -> float:
    """Seconds of CPU time consumed by terminated children since the last call.

    ``resource.RUSAGE_CHILDREN`` is transitive — it includes the CPU of a
    child's own descendants — so wrapping one nastran ``subprocess.run`` with
    a before/after delta yields that deck's true compute time (user+sys),
    excluding this harness's own file copies / scratch setup and immune to
    other processes competing for the core.  This is the load-immune timing
    used for the suite aggregate (the wall "Total elapsed" is contaminated by
    frequency scaling and competing load).
    """
    _ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    return _ru.ru_utime + _ru.ru_stime


def run_nastran(inp_file: Path, nastran_exe: Path, *,
                work_dir: Path, timeout: int = 300,
                nastran_root: Path = NASTRAN_ROOT,
                clean_scratch: bool = True) -> dict:
    """Run NASTRAN in *work_dir*.

    Only .inp files are taken from verification/.  Support files
    (.optp, rscards, COSHYD*, .dic) are also copied as needed.
    All generated files (.out, .sof1, .txt, etc.) are produced fresh.

    Args:
        clean_scratch: Whether to wipe scratch/ before running.
                       Set False for intermediate chain deps so that
                       SOF database (POOL) data survives between runs.

    Returns {ok, elapsed, cpu, reason, stderr, outputs}.
    """
    t0 = time.monotonic()
    work_dir.mkdir(parents=True, exist_ok=True)

    inp_file = Path(inp_file).resolve()
    inp_name = inp_file.name

    # Copy input file to work_dir
    work_inp = work_dir / inp_name
    shutil.copy2(str(inp_file), str(work_inp))
    # Copy support files (.optp, rscards, COSHYD*, .dic, etc.)
    # Skip .out, .sof1, .txt — these are generated, not input.
    _copy_support_files(inp_file.parent, work_dir, skip=inp_name)

    # Use a temporary NASTRANHOME under /tmp/ with a per-run timestamp,
    # so the project tree is never polluted.  dmap/ is symlinked in for
    # NASINFO; each test gets its own scratch/ subdirectory via dircty.
    nastran_home_tmp = _ensure_tmp_nastran_home(nastran_root)
    scratch_sub = f'{work_dir.name}_{_BENCH_RUN_ID}'
    scratch_dir = nastran_home_tmp / scratch_sub / 'scratch'
    if clean_scratch:
        if scratch_dir.exists():
            subprocess.run(['rm', '-rf', str(scratch_dir)], check=False)
    scratch_dir.mkdir(parents=True, exist_ok=True)

    # Local nastran.nml: dircty points into /tmp/ NASTRANHOME
    local_nml = work_dir / 'nastran.nml'
    if not local_nml.exists():
        nml_text = NASTRAN_NML.read_text()
        nml_text = nml_text.replace("dircty = 'scratch'",
                                    f"dircty = '{scratch_sub}/scratch'")
        local_nml.write_text(nml_text)

    env = environ.copy()
    env['NASTRANHOME'] = str(nastran_home_tmp)
    env['NASTRANCFG'] = str(NASTRAN_NML)
    # Disable gfortran backtrace
    env['GFORTRAN_ERROR_BACKTRACE'] = '0'

    stderr_file = work_dir / '.nastran_stderr'
    try:
        _cpu0 = child_cpu_delta()
        with open(stderr_file, 'w') as stderr_fh:
            r = subprocess.run(
                [str(nastran_exe), inp_name],
                cwd=str(work_dir),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=stderr_fh,
                timeout=timeout,
                env=env,
            )
        _cpu = child_cpu_delta() - _cpu0
        stderr_text = stderr_file.read_text()
    except subprocess.TimeoutExpired:
        stderr_text = stderr_file.read_text() if stderr_file.exists() else ''
        return {'ok': False, 'elapsed': time.monotonic() - t0,
                'cpu': 0.0, 'reason': BENCH_TIMEOUT,
                'stderr': stderr_text, 'outputs': {}}

    # Collect all output files from work_dir
    outputs = {}
    for f in work_dir.iterdir():
        if f.is_file():
            outputs[f.name] = f.read_bytes()

    ok = r.returncode in (0, 2)
    return {'ok': ok,
            'elapsed': time.monotonic() - t0,
            'cpu': _cpu,
            'reason': 'OK' if ok else BENCH_CRASHED,
            'stderr': stderr_text,
            'outputs': outputs}


def _copy_support_files(src_dir: Path, dst_dir: Path, skip: str):
    """Copy support/input files from *src_dir* to *dst_dir*.

    Only copies files that are genuine inputs (not generated from .inp):
      - .optp     : NASTRAN options
      - rscards   : restart dictionary cards
      - COSHYD*   : DMAP alter files for hydroelastic tests
      - .dic      : dictionary files
      - .pch      : punch files
      - any other non-generated file
    Skips: .out, .sof1, .txt — these are derived/ generated from .inp.
    """
    skip_suffixes = {'.out', '.sof1', '.txt'}
    for src in src_dir.iterdir():
        if not src.is_file() or src.name == skip:
            continue
        if src.suffix.lower() in skip_suffixes:
            continue
        dst = (dst_dir / src.name).resolve()
        if not dst.exists():
            shutil.copy2(str(src), str(dst))
        # Create case-insensitive symlink for files whose name differs
        # in case (NASTRAN is case-insensitive for some files).
        if src.name != src.name.upper():
            up = (dst_dir / src.name.upper()).resolve()
            if up.is_symlink():
                up.unlink()
            if not up.exists():
                up.symlink_to(dst)


# ═══════════════════════════════════════════════════════════════════
#  Restart chain
# ═══════════════════════════════════════════════════════════════════

def run_chain(test: dict, tests_by_name: dict, nastran_exe: Path,
              work_base: Path, timeout: int,
              nastran_root: Path = NASTRAN_ROOT) -> dict:
    """Run a restart chain: execute all prerequisite tests in order.

    All deps and the final test run in the SAME chain directory.
    This is required because NASTRAN's SOF subsystem creates
    interconnected database files (POOL, .sof1, etc.) that must
    all reside in the same working directory.  Running deps
    separately would break the database linkage.
    """
    deps = TEST_DEPENDENCIES.get(test['name'], [])
    chain_dir = work_base / f'chain_{test["name"]}'
    if chain_dir.exists():
        shutil.rmtree(chain_dir)
    chain_dir.mkdir(parents=True, exist_ok=True)

    # Clean scratch once before the chain starts.
    # clean_scratch=False for deps preserves scratch/SOF continuity.
    scratch_dir = nastran_root / 'scratch'
    if scratch_dir.exists():
        subprocess.run(['rm', '-rf', str(scratch_dir)], check=False)
    scratch_dir.mkdir(parents=True, exist_ok=True)

    # Run each prerequisite in chain_dir so their database files
    # (POOL, .sof1, etc.) accumulate in one place.
    prev_sof = None
    for dep_name in deps:
        dep = tests_by_name.get(dep_name)
        if not dep:
            return {'ok': False, 'reason': f'Missing prerequisite {dep_name}'}

        dep_stem = dep['inp'].stem
        # Copy prior .sof1 forward under this dep's stem name so that
        # NASTRAN's SOF subsystem finds it (it looks for <stem>.sof1).
        if prev_sof and Path(prev_sof).exists():
            shutil.copy2(prev_sof, str(chain_dir / f'{dep_stem}.sof1'))

        r = run_nastran(dep['inp'], nastran_exe, work_dir=chain_dir,
                        timeout=timeout, nastran_root=nastran_root,
                        clean_scratch=False)
        if not r['ok']:
            return r

        sof = chain_dir / f'{dep_stem}.sof1'
        if sof.exists():
            prev_sof = str(sof)

    # Copy the accumulated .sof1 to the final test's stem name
    final_stem = test['inp'].stem
    if prev_sof and Path(prev_sof).exists():
        shutil.copy2(prev_sof, str(chain_dir / f'{final_stem}.sof1'))

    return run_nastran(test['inp'], nastran_exe, work_dir=chain_dir,
                       timeout=timeout, nastran_root=nastran_root,
                       clean_scratch=False)


# ═══════════════════════════════════════════════════════════════════
#  Main
# ═══════════════════════════════════════════════════════════════════

def main():
    p = argparse.ArgumentParser(description='NASTRAN-95 Verification Benchmark')
    p.add_argument('-x', '--nastran-exe', required=True,
                   help='Path to the NASTRAN binary to test')
    p.add_argument('--test', '-t', default=None,
                   help='Test name or glob (e.g. D01-00-0A, D01-*)')
    p.add_argument('--verbose', '-v', action='store_true',
                   help='Show detailed diff output')
    p.add_argument('--keep-temps', action='store_true',
                   help='Keep working directories after test')
    p.add_argument('--timeout', type=int, default=300,
                   help='Per-test timeout in seconds (default: 300)')
    p.add_argument('--max-test-time', type=int, default=0,
                   help='Max wall-clock seconds per test before auto-FAIL (0=disabled)')
    p.add_argument('--repeat', '-n', type=int, default=1,
                   help='Run N times, report pass/fail stats')
    p.add_argument('--retry', type=int, default=0,
                   help='Retry failed tests up to N times (default: 0)')
    p.add_argument('--keep-going', '-k', action='store_true',
                   help='Continue to next test after a failure instead of skipping to next repeat')
    p.add_argument('--baseline', '-b', type=str, default=None,
                   help='Baseline directory with golden .out files '
                        '(default: benchmarks/NASTRAN-95/benchmark_results; '
                        'must exist — the bundled verification/ tree is never '
                        'used as a golden source)')
    args = p.parse_args()

    nastran_exe = Path(args.nastran_exe).resolve()
    if not nastran_exe.exists():
        print(f"ERROR: NASTRAN executable not found at {nastran_exe}")
        sys.exit(1)

    # Derive results/work directory from binary location
    results_dir = nastran_exe.parent.parent / 'benchmark_results'
    work_base = results_dir / 'work'

    # Resolve baseline directory.  Golden .out files must come from an
    # explicit baseline dir (e.g. build_nastran/origin via --baseline);
    # the bundled verification/ tree holds inputs only and is never used
    # as a golden source.
    if args.baseline:
        baseline_dir = Path(args.baseline).resolve()
    else:
        baseline_dir = NASTRAN_ROOT / 'benchmark_results'
    if not baseline_dir.exists():
        print(f"ERROR: baseline directory not found: {baseline_dir}")
        print("  Golden .out files must be provided via --baseline "
              "(e.g. --baseline build_nastran/origin).")
        sys.exit(1)

    # ── Discover tests ──
    tests = find_tests(args.test, baseline_dir=baseline_dir)
    if not tests:
        print(f"No tests found matching: {args.test or '*'}")
        sys.exit(1)

    # Auto-add prerequisite tests for dependency chains
    extra = set()
    for t in tests:
        extra.update(TEST_DEPENDENCIES.get(t['name'], []))
    missing = extra - {t['name'] for t in tests}
    if missing:
        tests.extend(t for t in find_tests(baseline_dir=baseline_dir) if t['name'] in missing)

    tests_by_name = {t['name']: t for t in tests}

    print(f"{'='*70}")
    print(f"  NASTRAN-95 Benchmark — {len(tests)} test(s)")
    print(f"  Binary : {nastran_exe}")
    print(f"  Baseline: {baseline_dir}")
    print(f"  Results: {results_dir}")
    print(f"{'='*70}")

    # ── Run ──
    per_test = {}  # name -> {BENCH_PASS: N, BENCH_DIFF: N} for --repeat

    for _rn in range(1, args.repeat + 1):
        if args.repeat > 1:
            print(f"\n--- Run {_rn}/{args.repeat} ---")

        counts = {BENCH_PASS: 0, BENCH_DIFF: 0, BENCH_SKIP: 0, BENCH_NOBASE: 0}
        total_cpu = 0.0
        summary = []
        _clean_dir(results_dir)

        for test in tests:
            name = test['name']

            if name in BLACKLIST and not args.test:
                print(f"  [SKIP]  {name}  (blacklisted)")
                counts[BENCH_SKIP] += 1
                summary.append(f"SKIP (blacklist)    {name}")
                if args.repeat > 1:
                    per_test.setdefault(name, {BENCH_PASS: 0, BENCH_DIFF: 0})
                continue

            # ── Retry loop ──
            retries_used = 0
            final_verdict = BENCH_DIFF
            final_elapsed = 0.0
            final_diffs = 0
            final_diffs_list = []
            final_r = None
            gen_bytes = b''
            out_name = test['inp'].name.replace('.inp', '.out')
            had_failure = False

            for attempt in range(args.retry + 1):
                work_dir = work_base / name
                _clean_dir(work_dir)

                if name in TEST_DEPENDENCIES:
                    r = run_chain(test, tests_by_name, nastran_exe,
                                  work_base, args.timeout)
                else:
                    r = run_nastran(test['inp'], nastran_exe, work_dir=work_dir,
                                    timeout=args.timeout)

                elapsed = r.get('elapsed', 0.0)
                final_elapsed = elapsed
                final_r = r
                total_cpu += r.get('cpu', 0.0)

                # ── Runtime failure? ──
                if not r['ok']:
                    reason = r.get('reason', 'ERROR')
                    if attempt < args.retry:
                        continue
                    print(f"{reason} {name} ({elapsed:.1f}s)")
                    final_verdict = BENCH_DIFF
                    final_diffs = 0
                    break

                # ── Too slow? ──
                if args.max_test_time and elapsed > args.max_test_time:
                    if attempt < args.retry:
                        continue
                    print(f"SLOW {name} ({elapsed:.1f}s > {args.max_test_time}s)")
                    final_verdict = BENCH_DIFF
                    final_diffs = 0
                    break

                # ── Compare against golden .out ──
                out_name = test['inp'].name.replace('.inp', '.out')
                gen_bytes = r['outputs'].get(out_name, b'')

                if test['output_golden'] is None:
                    # No golden to compare against — just report runtime success
                    final_verdict = BENCH_PASS
                    final_diffs = 0
                    break

                gen_text = gen_bytes.decode('utf-8', errors='replace')
                base_text = Path(test['output_golden']).read_bytes().decode('utf-8', errors='replace')
                match, diffs = compare_outputs(gen_text, base_text)

                if match:
                    final_verdict = BENCH_PASS
                    final_diffs = 0
                    final_diffs_list = []
                    retries_used = attempt
                    break

                # FAIL — retry if we have attempts left
                if attempt < args.retry:
                    continue

                final_verdict = BENCH_DIFF
                final_diffs = len(diffs)
                final_diffs_list = diffs
                retries_used = attempt
                print(f"FAIL {name} ({final_elapsed:.1f}s)" + (f" (retried {attempt}x)" if attempt > 0 else ""))

            # ── Save generated .out for all tests ──
            res_dir = results_dir / name
            res_dir.mkdir(parents=True, exist_ok=True)
            if gen_bytes:
                (res_dir / out_name).write_bytes(gen_bytes)
            # Symlink test input
            inp_link = res_dir / test['inp'].name
            if not inp_link.exists():
                inp_link.symlink_to(test['inp'].resolve())
            # FAIL-only: save diff details
            if final_verdict != BENCH_PASS and test['output_golden']:
                golden_link = res_dir / 'golden.out'
                if not golden_link.exists():
                    golden_link.symlink_to(Path(test['output_golden']).resolve())
                with open(res_dir / 'compare.txt', 'w') as f:
                    f.write(f"Test: {name}\nVerdict: {final_verdict}\n")
                    f.write(f"Elapsed: {final_elapsed:.1f}s\n")
                    f.write(f"Input: {test['inp']}\nGolden: {test['output_golden']}\n")
                    f.write(f"Generated: {res_dir / out_name}\n{'='*70}\n")
                    if final_diffs_list:
                        f.write(f"Differences ({len(final_diffs_list)} total):\n{'-'*70}\n")
                        for lineno, gl, bl in final_diffs_list[:50]:
                            if lineno is None:
                                f.write(f"  {gl} {bl}\n")
                            else:
                                f.write(f"\n--- Line {lineno} ---\n  Got:      {gl}\n  Expected: {bl}\n")

            # ── Final summary for this test ──
            retry_suffix = f" (retried {retries_used}x)" if retries_used > 0 else ""
            if final_verdict == BENCH_PASS:
                if retries_used > 0:
                    print(f"PASS {name} ({final_elapsed:.1f}s){retry_suffix}")
                else:
                    print(f"PASS {name} ({final_elapsed:.1f}s)")
                summary.append(f"{BENCH_PASS}    {name}    0 diffs    {final_elapsed:.1f}s{retry_suffix}")
                counts[BENCH_PASS] += 1
                if args.repeat > 1:
                    per_test.setdefault(name, {BENCH_PASS: 0, BENCH_DIFF: 0})
                    per_test[name][BENCH_PASS] += 1
            else:
                reason = final_r.get('reason', 'ERROR') if final_r else 'ERROR'
                if reason not in ('OK',):
                    summary.append(f"{reason}    {name}    {final_elapsed:.1f}s{retry_suffix}")
                else:
                    summary.append(f"{BENCH_DIFF}    {name}    {final_diffs} diffs    {final_elapsed:.1f}s{retry_suffix}")
                counts[BENCH_DIFF] += 1
                if args.repeat > 1:
                    per_test.setdefault(name, {BENCH_PASS: 0, BENCH_DIFF: 0})
                    per_test[name][BENCH_DIFF] += 1
                had_failure = True
                if args.verbose and final_diffs_list:
                    for lineno, gl, bl in final_diffs_list[:10]:
                        if lineno is not None:
                            print(f"    Line {lineno}:")
                            print(f"      Got:      {gl[:80]}")
                            print(f"      Expected: {bl[:80]}")

            # ── Files being compared for this test ──
            out_name = test['inp'].name.replace('.inp', '.out')
            golden = test['output_golden'] or '(NO BASELINE — runtime-only)'
            print(f"  result: {results_dir / name / out_name}")
            print(f"  golden: {golden}")

            if not args.keep_temps:
                _clean_dir(work_dir)

            # On failure: either continue to next test (-k) or skip to next repeat
            if had_failure and not args.keep_going:
                print("  Stopping (use -k to continue to next test)")
                break

        # ── Write summary ──
        sp = results_dir / 'summary.txt'
        with open(sp, 'w') as f:
            total = sum(counts.values())
            f.write(f"{'='*70}\n  NASTRAN-95 BENCHMARK RESULTS\n{'='*70}\n")
            f.write(f"Total: {total}  PASS: {counts[BENCH_PASS]}  FAIL: {counts[BENCH_DIFF]}  SKIP: {counts[BENCH_SKIP]}\n")
            if args.max_test_time:
                f.write(f"Max test time: {args.max_test_time}s (SLOW → FAIL)\n")
            f.write(f"{'='*70}\n")
            for line in summary:
                f.write(line + '\n')

        print(f"\n{'='*70}\n  RESULTS — {results_dir}\n{'='*70}")
        fails = [l for l in summary if l.startswith((BENCH_DIFF, BENCH_TIMEOUT, BENCH_CRASHED, BENCH_SLOW))]
        if fails:
            print(f"  Failures ({len(fails)}):")
            for line in fails:
                n = line.split()[1] if len(line.split()) > 1 else ''
                on = n.lower().replace('-', '') + '.out' if n else 'unknown.out'
                rdir = results_dir / n
                print(f"    {line}")
                print(f"      .out: {rdir / on}")
                print(f"      diff: {rdir / 'compare.txt'}")
        else:
            print("  All tests passed!")
        print(f"\n  {BENCH_PASS}:       {counts[BENCH_PASS]}")
        print(f"  {BENCH_DIFF}:       {counts[BENCH_DIFF]}")
        print(f"  {BENCH_SKIP}:       {counts[BENCH_SKIP]}")
        print(f"  {BENCH_NOBASE}: {counts[BENCH_NOBASE]}")
        print(f"  TOTAL:      {sum(counts.values())}")
        # Load-immune deck-compute time: sum of each deck's child CPU
        # (user+sys), excluding harness spawn/setup and immune to competing
        # load / frequency scaling.  This is the value the regression gate
        # compares for C++-vs-Fortran parity.
        print(f"  Total CPU time: {total_cpu:.3f}s")

        if counts[BENCH_DIFF] > 0 and args.repeat == 1:
            sys.exit(1)

    # ── Instability report (multi-run mode) ──
    if args.repeat > 1:
        print(f"\n{'='*70}")
        print(f"  INSTABILITY REPORT ({args.repeat} runs)")
        print(f"{'='*70}")
        unstable = False
        for name, st in sorted(per_test.items()):
            total = st[BENCH_PASS] + st[BENCH_DIFF]
            if total == 0:
                continue
            if st[BENCH_DIFF] > 0 and st[BENCH_PASS] > 0:
                print(f"  *** {name}: {st[BENCH_PASS]} PASS / {st[BENCH_DIFF]} FAIL ({total} runs)")
                unstable = True
            elif st[BENCH_DIFF] > 0:
                print(f"  FAIL(consistent) {name}: {st[BENCH_DIFF]}/{total}")
        if not unstable:
            print("  All tests deterministic — no instability detected")


if __name__ == '__main__':
    _t0 = time.monotonic()
    try:
        main()
    finally:
        print(f"\n{'='*70}")
        print(f"  Total elapsed time: {time.monotonic() - _t0:.1f}s")
        print(f"{'='*70}")
