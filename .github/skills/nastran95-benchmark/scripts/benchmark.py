#!/usr/bin/env python3
"""
NASTRAN-95 Verification Benchmark Script
==========================================
Runs verification test cases through a pre-built NASTRAN binary and compares
results against baseline (.out) files with fuzzy numerical matching.

Usage:
    pypy3 benchmark.py                                   # Full test run
    pypy3 benchmark.py --test D01-00-0A                  # Single test
    pypy3 benchmark.py --test D01-*                      # Wildcard pattern
    pypy3 benchmark.py -b /path/to/build                 # Custom build dir
    pypy3 benchmark.py -v                                # Show detailed diff
    pypy3 benchmark.py --keep-temps                      # Keep working dirs
    pypy3 benchmark.py --timeout 60                      # Per-test timeout
    pypy3 benchmark.py --max-test-time 30                # Auto-fail slow tests

Determinism: uses fixed work directory (build_dir/work/<name>) and fixed
scratch path (scratch/) so that GINO time-constant measurements are stable.
Work directories are cleaned before each test.
"""

import sys
import re
import shutil
import time
import argparse
import subprocess
from os import environ
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
NASTRAN_ROOT = PROJECT_ROOT / "benchmarks" / "NASTRAN-95"
NASTRAN_NML  = NASTRAN_ROOT / 'bin' / 'nastran.nml'

# ── Blacklist ──────────────────────────────────────────────────────
# BLACKLIST = {"D03-03-1A", "D12-01-1A", "T00-00-1A"}
BLACKLIST = {}

# ── Restart chains ─────────────────────────────────────────────────
TEST_DEPENDENCIES = {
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
#  Test discovery
# ═══════════════════════════════════════════════════════════════════

def find_tests(pattern=None):
    verif = NASTRAN_ROOT / 'verification'
    dirs = sorted(d for d in verif.iterdir()
                  if d.is_dir() and not d.name.startswith('.') and d.name != 'Archive')
    if pattern:
        dirs = sorted(verif.glob(pattern))

    tests = []
    archive_out = verif / 'Archive' / 'demoout'
    for d in dirs:
        name = d.name
        stem = name.lower().replace('-', '')
        inp = d / f'{stem}.inp'
        out = d / f'{stem}.out'
        if not out.exists():
            out = archive_out / f'{stem}.out'
        if inp.exists():
            tests.append({'name': name, 'dir': d, 'inp': inp,
                          'out': out if out.exists() else None,
                          'baseline_exists': out.exists()})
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
    """Remove contents of *d* without deleting the directory itself.
    Uses shell rm -rf for speed and to match the verified 200/200 shell loop."""
    if not d.exists():
        d.mkdir(parents=True, exist_ok=True)
        return
    subprocess.run(['rm', '-rf', str(d) + '/*'], check=False)


def run_nastran(inp_file: Path, nastran_exe: Path, *,
                work_dir: Path, timeout: int = 300) -> dict:
    """Run NASTRAN in *work_dir*.  Returns {ok, elapsed, reason, stderr, outputs}."""
    t0 = time.monotonic()
    work_dir.mkdir(parents=True, exist_ok=True)

    inp_file = Path(inp_file).resolve()
    inp_name = inp_file.name

    # Copy input file to work_dir so NASTRAN writes output alongside it
    work_inp = work_dir / inp_name
    shutil.copy2(str(inp_file), str(work_inp))
    # Copy support files (skip .out, skip the input itself)
    _copy_fixtures(inp_file.parent, work_dir, skip=inp_name)

    # Use fixed scratch and the ORIGINAL nastran.nml — exactly as the
    # verified 200/200 shell loop does.  No copy, no regex modification.
    # Use rm -rf (subprocess, atomic) instead of shutil.rmtree (TOCTOU race).
    scratch_dir = NASTRAN_ROOT / 'scratch'
    if scratch_dir.exists():
        subprocess.run(['rm', '-rf', str(scratch_dir)], check=False)
    scratch_dir.mkdir(parents=True, exist_ok=True)

    env = environ.copy()
    env['NASTRANHOME'] = str(NASTRAN_ROOT)
    env['NASTRANCFG'] = str(NASTRAN_NML)
    # Disable gfortran backtrace — it forks addr2line which inherits
    # the stderr pipe and causes communicate() to hang on pipe EOF.
    env['GFORTRAN_ERROR_BACKTRACE'] = '0'

    # Pass just the filename — NASTRAN has an 80-char argument buffer.
    # cwd is work_dir, so the file is found relative to it.
    #
    # ⚠️  stderr is written to a temp FILE, not a PIPE.
    # If stderr were a PIPE and gfortran spawned a child (e.g. backtrace
    # via addr2line), the child would inherit the write end of the pipe
    # and keep it open after the parent exits.  subprocess.run's internal
    # communicate() would then hang forever waiting for EOF on the pipe.
    # Using a regular file avoids the inheritance problem entirely.
    stderr_file = work_dir / '.nastran_stderr'
    try:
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
        stderr_text = stderr_file.read_text()
    except subprocess.TimeoutExpired:
        stderr_text = stderr_file.read_text() if stderr_file.exists() else ''
        return {'ok': False, 'elapsed': time.monotonic() - t0,
                'reason': 'TIMEOUT', 'stderr': stderr_text, 'outputs': {}}

    outputs = {}
    for f in work_dir.iterdir():
        if f.is_file():
            outputs[f.name] = f.read_bytes()

    ok = r.returncode in (0, 2)
    return {'ok': ok,
            'elapsed': time.monotonic() - t0,
            'reason': 'OK' if ok else f'CRASHED(exit={r.returncode})',
            'stderr': stderr_text,
            'outputs': outputs}


def _copy_fixtures(src_dir: Path, dst_dir: Path, skip: str):
    """Copy test fixture files from *src_dir* to *dst_dir*, excluding *skip*."""
    for src in src_dir.iterdir():
        if not src.is_file() or src.name == skip or src.suffix == '.out':
            continue
        dst = (dst_dir / src.name).resolve()
        if not dst.exists():
            shutil.copy2(str(src), str(dst))
        if src.name != src.name.upper():
            up = (dst_dir / src.name.upper()).resolve()
            # Remove stale broken symlink before recreating
            if up.is_symlink():
                up.unlink()
            if not up.exists():
                up.symlink_to(dst)


# ═══════════════════════════════════════════════════════════════════
#  Restart chain
# ═══════════════════════════════════════════════════════════════════

def run_chain(test: dict, tests_by_name: dict, nastran_exe: Path,
              work_base: Path, timeout: int) -> dict:
    deps = TEST_DEPENDENCIES.get(test['name'], [])
    chain_dir = work_base / f'chain_{test["name"]}'
    if chain_dir.exists():
        shutil.rmtree(chain_dir)
    chain_dir.mkdir(parents=True, exist_ok=True)

    prev_sof = None
    for dep_name in deps:
        dep = tests_by_name.get(dep_name)
        if not dep:
            return {'ok': False, 'reason': f'Missing prerequisite {dep_name}'}
        stem = dep['inp'].stem
        if prev_sof and Path(prev_sof).exists():
            shutil.copy2(prev_sof, str(chain_dir / f'{stem}.sof1'))
        r = run_nastran(dep['inp'], nastran_exe, work_dir=chain_dir, timeout=timeout)
        if not r['ok']:
            return r
        sof = chain_dir / f'{stem}.sof1'
        if sof.exists():
            prev_sof = str(sof)

    stem = test['inp'].stem
    if prev_sof and Path(prev_sof).exists():
        shutil.copy2(prev_sof, str(chain_dir / f'{stem}.sof1'))
    return run_nastran(test['inp'], nastran_exe, work_dir=chain_dir, timeout=timeout)


# ═══════════════════════════════════════════════════════════════════
#  Main
# ═══════════════════════════════════════════════════════════════════

def main():
    p = argparse.ArgumentParser(description='NASTRAN-95 Verification Benchmark')
    p.add_argument('--build-dir', '-b', default=None,
                   help='Build directory containing bin/nastran')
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
    args = p.parse_args()

    build_dir = Path(args.build_dir) if args.build_dir else PROJECT_ROOT / 'build_nastran' / 'nastran_fort'
    nastran_exe = build_dir / 'bin' / 'nastran'

    if not nastran_exe.exists():
        print(f"ERROR: NASTRAN executable not found at {nastran_exe}")
        sys.exit(1)

    # ── Discover tests ──
    tests = find_tests(args.test)
    if not tests:
        print(f"No tests found matching: {args.test or '*'}")
        sys.exit(1)

    extra = set()
    for t in tests:
        extra.update(TEST_DEPENDENCIES.get(t['name'], []))
    missing = extra - {t['name'] for t in tests}
    if missing:
        tests.extend(t for t in find_tests() if t['name'] in missing)

    tests_by_name = {t['name']: t for t in tests}

    print(f"{'='*70}")
    print(f"  NASTRAN-95 Benchmark — {len(tests)} test(s)")
    print(f"  Binary : {nastran_exe}")
    print(f"  Build  : {build_dir}")
    print(f"{'='*70}")

    # ── Run ──
    counts = {'PASS': 0, 'FAIL': 0, 'SKIP': 0, 'NOBASELINE': 0}
    summary = []
    results_dir = build_dir / 'results'
    results_dir.mkdir(parents=True, exist_ok=True)

    work_base = build_dir / 'work'

    for test in tests:
        name = test['name']

        if name in BLACKLIST and not args.test:
            print(f"  [SKIP]  {name}  (blacklisted)")
            counts['SKIP'] += 1
            summary.append(f"SKIP (blacklist)    {name}")
            continue

        if not test['baseline_exists']:
            print(f"  [SKIP]  {name}  (no baseline)")
            counts['SKIP'] += 1
            continue

        print(f"  [RUN]   {name} ...", end=' ', flush=True)

        work_dir = work_base / name
        _clean_dir(work_dir)   # match shell loop: rm -rf work_dir/*

        if name in TEST_DEPENDENCIES:
            r = run_chain(test, tests_by_name, nastran_exe, work_base, args.timeout)
        else:
            r = run_nastran(test['inp'], nastran_exe, work_dir=work_dir, timeout=args.timeout)

        elapsed = r.get('elapsed', 0.0)

        if not r['ok']:
            reason = r.get('reason', 'ERROR')
            print(f"{reason} ({elapsed:.1f}s)")
            counts['FAIL'] += 1
            summary.append(f"{reason}    {name}    {elapsed:.1f}s")
            if not args.keep_temps:
                _clean_dir(work_dir)
            continue

        if args.max_test_time and elapsed > args.max_test_time:
            print(f"SLOW ({elapsed:.1f}s > {args.max_test_time}s)")
            counts['FAIL'] += 1
            summary.append(f"SLOW    {name}    {elapsed:.1f}s")
            if not args.keep_temps:
                _clean_dir(work_dir)
            continue

        out_name = test['inp'].name.replace('.inp', '.out')
        gen_bytes = r['outputs'].get(out_name, b'')
        gen_text = gen_bytes.decode('utf-8', errors='replace')
        base_text = Path(test['out']).read_bytes().decode('utf-8', errors='replace')
        match, diffs = compare_outputs(gen_text, base_text)

        res_dir = results_dir / name
        res_dir.mkdir(parents=True, exist_ok=True)
        (res_dir / out_name).write_bytes(gen_bytes)
        if not (res_dir / test['inp'].name).exists():
            (res_dir / test['inp'].name).symlink_to(test['inp'].resolve())
        bl = res_dir / 'baseline.out'
        if not bl.exists() and test['baseline_exists']:
            bl.symlink_to(Path(test['out']).resolve())

        with open(res_dir / 'compare.txt', 'w') as f:
            f.write(f"Test: {name}\nVerdict: {'PASS' if match else 'FAIL'}\n")
            f.write(f"Elapsed: {elapsed:.1f}s\n")
            f.write(f"Input: {test['inp']}\nBaseline: {test['out']}\n")
            f.write(f"Generated: {res_dir / out_name}\n{'='*70}\n")
            if diffs:
                f.write(f"Differences ({len(diffs)} total):\n{'-'*70}\n")
                for lineno, gl, bl in diffs[:50]:
                    if lineno is None:
                        f.write(f"  {gl} {bl}\n")
                    else:
                        f.write(f"\n--- Line {lineno} ---\n  Got:      {gl}\n  Expected: {bl}\n")

        verdict = 'PASS' if match else 'FAIL'
        summary.append(f"{verdict}    {name}    {len(diffs)} diffs    {elapsed:.1f}s")
        counts[verdict] += 1

        if match:
            print(f"PASS ({elapsed:.1f}s)")
        else:
            print(f"FAIL ({elapsed:.1f}s)")
            if args.verbose:
                for lineno, gl, bl in diffs[:10]:
                    if lineno is not None:
                        print(f"    Line {lineno}:")
                        print(f"      Got:      {gl[:80]}")
                        print(f"      Expected: {bl[:80]}")

        if not args.keep_temps:
            _clean_dir(work_dir)

    # ── Write summary ──
    sp = results_dir / 'summary.txt'
    with open(sp, 'w') as f:
        total = sum(counts.values())
        f.write(f"{'='*70}\n  NASTRAN-95 BENCHMARK RESULTS\n{'='*70}\n")
        f.write(f"Total: {total}  PASS: {counts['PASS']}  FAIL: {counts['FAIL']}  SKIP: {counts['SKIP']}\n")
        if args.max_test_time:
            f.write(f"Max test time: {args.max_test_time}s (SLOW → FAIL)\n")
        f.write(f"{'='*70}\n")
        for line in summary:
            f.write(line + '\n')

    print(f"\n{'='*70}\n  RESULTS — {results_dir}\n{'='*70}")
    fails = [l for l in summary if l.startswith(('FAIL', 'TIMEOUT', 'CRASHED', 'SLOW'))]
    if fails:
        print(f"  Failures ({len(fails)}):")
        for line in fails:
            print(f"    {line}")
    else:
        print("  All tests passed!")
    print(f"\n  PASS:       {counts['PASS']}")
    print(f"  FAIL:       {counts['FAIL']}")
    print(f"  SKIP:       {counts['SKIP']}")
    print(f"  NO BASELINE: {counts['NOBASELINE']}")
    print(f"  TOTAL:      {sum(counts.values())}")

    if counts['FAIL'] > 0:
        sys.exit(1)


if __name__ == '__main__':
    main()
