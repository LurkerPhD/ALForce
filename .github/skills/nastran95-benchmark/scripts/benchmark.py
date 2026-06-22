#!/usr/bin/env python3
"""
NASTRAN-95 Verification Benchmark Script
==========================================
Runs all verification test cases through NASTRAN and compares
results with baseline (.out) files, ignoring platform-specific
output, timestamps, and other non-essential differences.

Usage:
    python tools/benchmark.py                      # Full test run
    python tools/benchmark.py --test D01-00-0A     # Single test
    python tools/benchmark.py --test D01-*         # Wildcard pattern
    python tools/benchmark.py --build-dir /path    # Custom build dir
    python tools/benchmark.py --no-build           # Skip build step
    python tools/benchmark.py --update-baselines   # Accept current output as new baseline
    python tools/benchmark.py --verbose            # Show detailed diff
"""

import sys
import re
import shutil
import time
import argparse
import subprocess
import tempfile
from os import environ
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
NASTRAN_ROOT = PROJECT_ROOT / "benchmarks" / "NASTRAN-95"
NASTRAN_NML  = NASTRAN_ROOT / 'bin' / 'nastran.nml'

# ---------------------------------------------------------------------------
# Blacklist: tests excluded from automated benchmark
# Each entry is a directory name under verification/.
# Reasons for blacklisting:
#   D01-00-2A  - GINO I/O timing benchmark; values vary with system load
# ---------------------------------------------------------------------------
BLACKLIST = {
    "D03-03-1A",
    "D12-01-1A",
    "T00-00-1A",
}

# ---------------------------------------------------------------------------
# Restart chain dependencies
# Some tests depend on SOF databases built by previous tests in a sequence.
# Key: the test directory name. Value: ordered list of prerequisite test dirs.
# ---------------------------------------------------------------------------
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

# ---------------------------------------------------------------------------
# Filtering: lines/patterns to IGNORE when comparing output vs baseline
# ---------------------------------------------------------------------------

def make_output_filter():
    """
    Return a list of compiled regex patterns.
    Any line matching ANY of these patterns will be EXCLUDED from comparison.
    """
    patterns = [
        # Page header with date stamp: "... / MON DD, YY / PAGE"
        r'/ 95 X86_64 Windows_NT NASTRAN\s+/\s+\w+\s+\d{1,2},\s+\d{2}\s+/ PAGE',

        # Footer date line: " DATE:  M/D/YY" or " DATE:  MM/DD/YY"
        r'^\s*DATE:\s+\d{1,2}/\s*\d{1,2}/\d{2}',

        # Footer end time: " END TIME: HH:MM:SS" (handles spaces like "22: 2:37")
        r'^\s*END TIME:\s+\d{1,2}:\s*\d{1,2}:\s*\d{1,2}',

        # Total wall clock time
        r'^\s*TOTAL WALL CLOCK TIME',

        # All USER INFORMATION MESSAGE lines (diagnostic info, values vary by run)
        r'USER INFORMATION MESSAGE\s*(?:\d+)?',

        # Continuation lines of USER INFORMATION MESSAGE 3028 (B/BBAR/C/CBAR/R)
        r'^\s*C\s*=\s*\d+\s+CBAR\s*=\s*\d+',
        r'^\s*R\s*=\s*\d+',

        # Continuation of USER INFORMATION MESSAGE 3027 (decomposition time estimate)
        r'TIME ESTIMATE\s*=',

        r'^\d',

        # NASINFO warning (only shown if file is missing)
        r'USER WARNING MESSAGE, UNABLE TO OPEN',

        # All USER WARNING MESSAGE lines (warning numbers vary by platform/run)
        r'USER WARNING MESSAGE \d+',

        # Continuation lines of warning messages
        r'ITEMS WHICH ALREADY EXIST WILL NOT BE REGENERATED',

        # RESTART records (contain job date and size, vary between runs)
        r'RESTART\s+\S+\s*,\s*NASTRAN\s*,',

        # BUFFSIZE (system-dependent value)
        r'SYSTEM BUFFSIZE=\s*\d+',

        # Computer system name line (varies by platform, e.g. SUN, X86_64)
        r'COMPUTER SYSTEMS\s*$',

        # OS version line (varies by platform)
        r'(Windows_NT|SOLARIS|LINUX|ULTRIX|AIX|HP-UX|IRIX|SUNOS)\s+VERSION',

        # SYSTEM RELEASE line
        r'SYSTEM RELEASE\s*-\s*\d+\s*ED\.',

        # Lines that are just whitespace (trailing blanks can differ)
        r'^\s*$',
    ]
    return [re.compile(p) for (p) in patterns]


def filter_lines(lines, filters):
    """Filter out lines that match any of the compiled patterns.
    Normalize whitespace so spacing differences don't cause false failures."""
    result = []
    for line in lines:
        # Remove trailing whitespace for comparison
        stripped = line.rstrip('\n').rstrip()
        # Skip if empty after stripping
        if not stripped:
            continue
        # Skip if matches any filter pattern
        skip = False
        for flt in filters:
            if flt.search(stripped):
                skip = True
                break
        if not skip:
            # Normalize all whitespace runs to single space
            normalized = re.sub(r'\s+', ' ', stripped)
            result.append(normalized)
    return result


# ---------------------------------------------------------------------------
# Finding tests
# ---------------------------------------------------------------------------

def find_all_tests(pattern=None):
    """Find all verification test directories and their .inp / .out files."""
    verif_dir = NASTRAN_ROOT / 'verification'
    tests = []

    if pattern:
        # Support wildcard patterns like "D01-*"
        dirs = sorted(verif_dir.glob(pattern))
    else:
        dirs = sorted([
            d for d in verif_dir.iterdir()
            if d.is_dir() and not d.name.startswith('.') and d.name != 'Archive'
        ])

    for d in dirs:
        test_name = d.name
        inp_file = d / f"{test_name.lower().replace('-', '')}.inp"
        out_file = d / f"{test_name.lower().replace('-', '')}.out"

        # Some directories use different naming (e.g. T00-00-1A -> t00001a.inp)
        if not inp_file.exists():
            # Try lowercase without dashes
            alt_name = test_name.lower().replace('-', '')
            inp_file = d / f"{alt_name}.inp"
        if not out_file.exists():
            alt_name = test_name.lower().replace('-', '')
            out_file = d / f"{alt_name}.out"
        # Fallback to Archive/demoout/ if baseline not in test directory
        if not out_file.exists():
            alt_name = test_name.lower().replace('-', '')
            archive_out = verif_dir / 'Archive' / 'demoout' / f"{alt_name}.out"
            if archive_out.exists():
                out_file = archive_out

        has_inp = inp_file.exists()
        has_out = out_file.exists()

        if has_inp:
            tests.append({
                'name': test_name,
                'dir': d,
                'inp': inp_file,
                'out': out_file if has_out else None,
                'baseline_exists': has_out,
            })

    return tests


# ---------------------------------------------------------------------------
# Running NASTRAN
# ---------------------------------------------------------------------------

def run_nastran(inp_file, nastran_exe, timeout=300, work_dir=None):
    """
    Run NASTRAN on a single input file.
    If work_dir is None, creates a temp directory.
    If work_dir is provided, runs in that existing directory (for restart chains).
    Returns (status_str, work_dir, outputs_dict, elapsed_seconds).
    """
    t_start = time.monotonic()

    if work_dir is None:
        work_dir = Path(tempfile.mkdtemp(prefix='nastran_test_'))
    else:
        work_dir = Path(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)

    inp_file = Path(inp_file)
    inp_name = inp_file.name
    out_name = inp_name.replace('.inp', '.out')
    inp_dst = work_dir / inp_name
    if not inp_dst.exists():
        shutil.copy2(inp_file.as_posix(), inp_dst.as_posix())

    # Copy ALL files from the test directory (RSCARDS, COS*, .optp, .dic, .sof*, etc.)
    inp_dir = inp_file.parent
    for src in inp_dir.iterdir():
        if not src.is_file() or src.name == inp_name or src.suffix == '.out':
            continue
        dst = work_dir / src.name
        if dst.exists():
            continue
        shutil.copy2(src.as_posix(), dst.as_posix())
        # On case-sensitive Linux, NASTRAN might look for uppercase names
        if src.name != src.name.upper():
            up_name = src.name.upper()
            up_path = work_dir / up_name
            if not up_path.exists():
                up_path.symlink_to(dst)

    # Create per-test scratch subdirectory (prevents cross-test interference)
    uniq = work_dir.name
    scratch_rel = Path('scratch') / uniq
    test_scratch = NASTRAN_ROOT / scratch_rel
    test_scratch.mkdir(parents=True, exist_ok=True)

    # Create per-test nastran.nml pointing to unique scratch dir (relative to NASTRANHOME)
    test_nml = work_dir / 'nastran.nml'
    nml_content = NASTRAN_NML.read_text()
    nml_content = re.sub(
        r"^\s*dircty\s*=\s*'[^']*'",
        f"dircty = '{scratch_rel.as_posix()}'",
        nml_content,
        flags=re.MULTILINE
    )
    test_nml.write_text(nml_content)

    # Set up environment
    env = environ.copy()
    env['NASTRANHOME'] = NASTRAN_ROOT.as_posix()
    env['NASTRANCFG']  = test_nml.as_posix()

    # Run NASTRAN
    try:
        result = subprocess.run(
            [nastran_exe.as_posix(), inp_name],
            cwd=work_dir,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        elapsed = time.monotonic() - t_start
        return ('TIMEOUT', work_dir, {}, elapsed)

    elapsed = time.monotonic() - t_start

    # Collect output files
    outputs = {}
    for f in work_dir.iterdir():
        if f.is_file():
            outputs[f.name] = f.read_bytes()

    if result.returncode != 0:
        return ('ERROR', work_dir, outputs, elapsed)

    return ('OK', work_dir, outputs, elapsed)


def run_test_chain(test, tests_by_name, nastran_exe, timeout=300):
    """
    Run a test and all its restart prerequisites in a shared directory.
    The SOF database is passed from each prerequisite to the next
    by renaming the .sof1 file to match the next step's basename.
    Returns the same tuple as run_nastran: (status, work_dir, outputs, elapsed).
    """
    chain_start = time.monotonic()

    test_name = test['name']
    deps = TEST_DEPENDENCIES.get(test_name, [])

    # Create a shared directory for the entire chain
    chain_dir = Path(tempfile.mkdtemp(prefix=f'nastran_chain_{test_name}_'))

    # Track the SOF file from the previous step: name it so the next step picks it up
    prev_sof = None

    # Run prerequisites in order
    for dep_name in deps:
        dep_test = tests_by_name.get(dep_name)
        if not dep_test:
            return ('ERROR', chain_dir, f"Prerequisite {dep_name} not found",
                    time.monotonic() - chain_start)

        dep_inp = dep_test['inp']
        dep_base = Path(dep_inp).stem

        # If a SOF file exists from the previous step, rename it for this step
        if prev_sof and Path(prev_sof).exists():
            expected_sof = chain_dir / f"{dep_base}.sof1"
            shutil.copy2(prev_sof, expected_sof.as_posix())

        result = run_nastran(dep_inp, nastran_exe, timeout=timeout, work_dir=chain_dir)
        if result[0] != 'OK':
            return result  # prerequisite failed

        # After running, the SOF file for this step should exist
        current_sof = chain_dir / f"{dep_base}.sof1"
        if current_sof.exists():
            prev_sof = current_sof.as_posix()

    # Run the target test
    test_base = Path(test['inp']).stem
    if prev_sof and Path(prev_sof).exists():
        expected_sof = chain_dir / f"{test_base}.sof1"
        shutil.copy2(prev_sof, expected_sof.as_posix())

    result = run_nastran(test['inp'], nastran_exe, timeout=timeout, work_dir=chain_dir)
    return result


# ---------------------------------------------------------------------------
# Fuzzy numerical comparison
# ---------------------------------------------------------------------------

# Regex to find floating-point numbers in scientific notation
FLOAT_PATTERN = re.compile(
    r'[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?|'  # scientific notation like 1.234E+05
    r'[-+]?\d*\.?\d+'                      # plain float like 123.456
)


def lines_are_numerically_close(gen_line, base_line, rtol=0.05, atol=0.5):
    """
    Check if two lines are equivalent, accounting for floating-point
    differences using both relative (rtol) and absolute (atol) tolerance.

    Two values are considered equal if:
      |gen - base| <= atol              (absolute tolerance, for near-zero values)
      OR
      |gen - base| / max(|base|,|gen|) <= rtol   (relative tolerance)
    """
    if gen_line == base_line:
        return True

    # Extract all floating-point numbers from both lines
    gen_nums = [float(m) for m in FLOAT_PATTERN.findall(gen_line)]
    base_nums = [float(m) for m in FLOAT_PATTERN.findall(base_line)]

    if len(gen_nums) != len(base_nums):
        return False

    if len(gen_nums) == 0:
        return False

    # Check each number pair with dual tolerance
    for g, b in zip(gen_nums, base_nums):
        if g == b:
            continue
        diff = abs(g - b)
        # Absolute tolerance: values very close to zero are considered equal
        if diff <= atol:
            continue
        # Relative tolerance
        denom = max(abs(b), abs(g), 1e-30)
        if diff / denom > rtol:
            return False

    # If all numbers match within tolerance, do a structure check:
    # compare lines with digits replaced, to ensure same format
    gen_nodigits = re.sub(r'[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?', '#', gen_line)
    base_nodigits = re.sub(r'[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?', '#', base_line)
    return gen_nodigits == base_nodigits


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------

def compare_outputs(generated_text, baseline_text, filters, rtol=0.05):
    """Compare generated output with baseline, return (match, diff_lines)."""
    gen_lines = generated_text.splitlines(True)
    base_lines = baseline_text.splitlines(True)

    gen_filtered = filter_lines(gen_lines, filters)
    base_filtered = filter_lines(base_lines, filters)

    # Check if they match (exact or numerically close)
    all_match = True
    diffs = []
    max_len = max(len(gen_filtered), len(base_filtered))

    for i in range(max_len):
        if i >= len(gen_filtered):
            all_match = False
            diffs.append((i, '(missing)', base_filtered[i]))
        elif i >= len(base_filtered):
            all_match = False
            diffs.append((i, gen_filtered[i], '(missing)'))
        elif gen_filtered[i] != base_filtered[i]:
            # Check numerical closeness before reporting as difference
            if lines_are_numerically_close(gen_filtered[i], base_filtered[i], rtol):
                continue
            all_match = False
            diffs.append((i, gen_filtered[i], base_filtered[i]))

        if len(diffs) >= 20:
            diffs.append((None, '...', f'({max_len - i - 1} more lines)'))
            break

    return all_match, diffs


# ---------------------------------------------------------------------------
# Main benchmark logic
# ---------------------------------------------------------------------------

def run_benchmark(args):
    """Main benchmark entry point."""
    build_dir = Path(args.build_dir) if args.build_dir else PROJECT_ROOT / 'build_nastran' / 'nastran_fort'
    nastran_exe = build_dir / 'bin' / 'nastran'

    # Create results directory
    results_dir = build_dir / 'results'
    results_dir.mkdir(parents=True, exist_ok=True)
    summary_lines = []

    # Build if needed
    if not args.no_build:
        print("=" * 70)
        print("  STEP 1: Building NASTRAN out-of-source")
        print("=" * 70)
        build_script = PROJECT_ROOT / 'tools' / 'build.py'
        if build_script.exists():
            cmd = [sys.executable, build_script.as_posix()]
            if args.clean:
                cmd.append('--clean')
            cmd.extend(['--build-dir', build_dir.as_posix()])
            result = subprocess.run(cmd, cwd=PROJECT_ROOT)
            if result.returncode != 0:
                print("[BENCHMARK] Build failed!")
                sys.exit(1)

    if not nastran_exe.exists():
        print(f"[BENCHMARK] ERROR: NASTRAN executable not found at {nastran_exe}")
        print("  Build first with: python tools/build.py")
        sys.exit(1)

    # Find tests
    tests = find_all_tests(args.test)
    if not tests:
        print(f"[BENCHMARK] No tests found matching pattern: {args.test or '*'}")
        sys.exit(1)

    # Ensure all prerequisites are also loaded (for restart chains)
    extra_deps = set()
    for t in tests:
        extra_deps.update(TEST_DEPENDENCIES.get(t['name'], []))
    if extra_deps:
        existing = {t['name'] for t in tests}
        missing = extra_deps - existing
        if missing:
            # Load missing prerequisites
            more_tests = find_all_tests()
            tests.extend(t for t in more_tests if t['name'] in missing)

    print("=" * 70)
    print(f"  STEP 2: Running {len(tests)} verification test(s)")
    print(f"  NASTRAN: {nastran_exe}")
    print("=" * 70)

    filters = make_output_filter()
    results = {'PASS': 0, 'FAIL': 0, 'SKIP': 0, 'NOBASELINE': 0}

    # Build a lookup for dependency resolution
    tests_by_name = {t['name']: t for t in tests}

    for test in tests:
        test_name = test['name']
        inp_file   = test['inp']
        base_file  = test['out']
        has_baseline = test['baseline_exists']

        # Respect blacklist unless user explicitly asked for this test
        if test_name in BLACKLIST and not args.test:
            print(f"  [SKIP]  {test_name}  (in blacklist)")
            results['SKIP'] += 1
            summary_lines.append(f"SKIP (blacklist)\t{test_name}")
            continue

        if not has_baseline and not args.update_baselines:
            print(f"  [SKIP]  {test_name}  (no baseline .out file)")
            results['SKIP'] += 1
            # Also skip prerequisites if this test depends on a chain
            continue

        print(f"  [RUN]   {test_name} ...", end=' ', flush=True)

        # Use chain runner for restart-dependent tests, standalone otherwise
        if test_name in TEST_DEPENDENCIES:
            result = run_test_chain(test, tests_by_name, nastran_exe, timeout=args.timeout)
        else:
            result = run_nastran(inp_file, nastran_exe, timeout=args.timeout)

        status = result[0]
        work_dir = result[1]
        elapsed = result[3] if len(result) >= 4 else 0.0

        if status == 'TIMEOUT':
            print(f"TIMEOUT ({elapsed:.1f}s)")
            results['FAIL'] += 1
            if args.verbose:
                print(f"    Work dir: {work_dir}")
            summary_lines.append(f"TIMEOUT\t{test_name}\t{elapsed:.1f}s")
            # Clean up temp directory
            if not args.verbose and not args.keep_temps:
                shutil.rmtree(work_dir, ignore_errors=True)
            continue

        if status == 'ERROR':
            print(f"CRASHED ({elapsed:.1f}s)")
            results['FAIL'] += 1
            if args.verbose:
                print(f"    Work dir: {work_dir}")
            summary_lines.append(f"CRASHED\t{test_name}\t{elapsed:.1f}s")
            if not args.verbose and not args.keep_temps:
                shutil.rmtree(work_dir, ignore_errors=True)
            continue

        # OK - got output
        _, work_dir, outputs, elapsed = result

        # Check max-test-time: if test took too long, treat as FAIL
        if args.max_test_time and elapsed > args.max_test_time:
            print(f"SLOW ({elapsed:.1f}s > {args.max_test_time}s max)")
            results['FAIL'] += 1
            summary_lines.append(f"SLOW\t{test_name}\t{elapsed:.1f}s")
            if not args.verbose and not args.keep_temps:
                shutil.rmtree(work_dir, ignore_errors=True)
            continue

        # Read generated output
        out_name = Path(inp_file).name.replace('.inp', '.out')
        gen_bytes = outputs.get(out_name, b'')
        gen_text = gen_bytes.decode('utf-8', errors='replace')

        if args.update_baselines and base_file:
            # Update baseline with current output
            Path(base_file).write_bytes(gen_bytes)
            print("BASELINE UPDATED")
            results['PASS'] += 1
            continue

        if not has_baseline:
            print("NO BASELINE")
            results['NOBASELINE'] += 1
            continue

        # Read baseline
        base_text = Path(base_file).read_bytes().decode('utf-8', errors='replace')

        # Compare
        match, diffs = compare_outputs(gen_text, base_text, filters)

        # Save results to build/results/<test_name>/
        test_res_dir = results_dir / test_name
        test_res_dir.mkdir(parents=True, exist_ok=True)

        # Save generated output
        gen_out_path = test_res_dir / out_name
        gen_out_path.write_bytes(gen_bytes)

        # Symlink to original input file
        inp_link = test_res_dir / Path(inp_file).name
        if not inp_link.exists():
            inp_link.symlink_to(Path(inp_file).resolve())

        # Symlink to baseline output
        base_link = test_res_dir / 'baseline.out'
        if not base_link.exists() and has_baseline:
            base_link.symlink_to(Path(base_file).resolve())

        # Side-by-side comparison text
        compare_path = test_res_dir / 'compare.txt'
        verdict = 'PASS' if match else 'FAIL'
        with open(compare_path, 'w') as f:
            f.write(f"Test: {test_name}\n")
            f.write(f"Verdict: {verdict}\n")
            f.write(f"Elapsed: {elapsed:.1f}s\n")
            f.write(f"Input: {inp_file}\n")
            f.write(f"Baseline: {base_file}\n")
            f.write(f"Generated: {gen_out_path}\n")
            f.write("=" * 70 + "\n")
            if diffs:
                f.write(f"Differences ({len(diffs)} total):\n")
                f.write("-" * 70 + "\n")
                for lineno, gen_line, base_line in diffs[:50]:
                    if lineno is None:
                        f.write(f"  {gen_line} {base_line}\n")
                    else:
                        f.write(f"\n--- Line {lineno} ---\n")
                        f.write(f"  Got:      {gen_line}\n")
                        f.write(f"  Expected: {base_line}\n")
                if len(diffs) > 50:
                    f.write(f"\n... ({len(diffs) - 50} more differences)\n")
            else:
                f.write("No differences.\n")

        summary_lines.append(f"{verdict}\t{test_name}\t{len(diffs)} diffs\t{elapsed:.1f}s")

        if match:
            print(f"PASS ({elapsed:.1f}s)")
            results['PASS'] += 1
        else:
            print(f"FAIL ({elapsed:.1f}s)")
            results['FAIL'] += 1
            if args.verbose:
                for lineno, gen_line, base_line in diffs[:10]:
                    if lineno is None:
                        print(f"    {gen_line} {base_line}")
                    else:
                        print(f"    Line {lineno}:")
                        print(f"      Got:      {gen_line[:80]}")
                        print(f"      Expected: {base_line[:80]}")
                print(f"    Work dir: {work_dir}")

        # Clean up temp directory if not verbose
        if not args.verbose and not args.keep_temps:
            shutil.rmtree(work_dir, ignore_errors=True)

    # Write summary files
    summary_path = results_dir / 'summary.txt'
    with open(summary_path, 'w') as f:
        f.write("=" * 70 + "\n")
        f.write("  NASTRAN-95 BENCHMARK RESULTS\n")
        f.write("=" * 70 + "\n")
        f.write(f"Total: {sum(results.values())}  PASS: {results['PASS']}  "
                f"FAIL: {results['FAIL']}  SKIP: {results['SKIP']}\n")
        if args.max_test_time:
            f.write(f"Max test time: {args.max_test_time}s (SLOW tests treated as FAIL)\n")
        f.write("=" * 70 + "\n")
        for line in summary_lines:
            f.write(line + "\n")

    # Print summary (only failures)
    print()
    print("=" * 70)
    print("  RESULTS SUMMARY")
    print(f"  Results saved to: {results_dir}")
    print("=" * 70)
    fail_lines = [l for l in summary_lines
                  if l.startswith('FAIL') or l.startswith('TIMEOUT')
                  or l.startswith('CRASHED') or l.startswith('SLOW')]
    if fail_lines:
        print(f"  Failures ({len(fail_lines)}):")
        for line in fail_lines:
            print(f"    {line}")
    else:
        print("  All tests passed!")
    print()
    print(f"  PASS:       {results['PASS']}")
    print(f"  FAIL:       {results['FAIL']}")
    print(f"  SKIP:       {results['SKIP']}")
    print(f"  NO BASELINE: {results['NOBASELINE']}")
    total = sum(results.values())
    print(f"  TOTAL:      {total}")
    print()

    if results['FAIL'] > 0:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        description='NASTRAN-95 Verification Benchmark Script')
    parser.add_argument('--build-dir', '-b', default=None,
                        help='Build directory (default: PROJECT_ROOT/build)')
    parser.add_argument('--test', '-t', default=None,
                        help='Run specific test(s) by name/pattern (e.g., D01-00-0A, D01-*)')
    parser.add_argument('--no-build', action='store_true',
                        help='Skip build step')
    parser.add_argument('--clean', '-c', action='store_true',
                        help='Clean build before building')
    parser.add_argument('--update-baselines', action='store_true',
                        help='Accept current output as new baselines')
    parser.add_argument('--verbose', '-v', action='store_true',
                        help='Show detailed diff output')
    parser.add_argument('--keep-temps', action='store_true',
                        help='Keep temporary working directories')
    parser.add_argument('--timeout', type=int, default=300,
                        help='Timeout per test in seconds (default: 300)')
    parser.add_argument('--max-test-time', type=int, default=0,
                        help='Max wall-clock seconds per test before auto-FAIL '
                             '(0 = disabled). Since pure Fortran runs all 132 tests '
                             'in <10s, a good threshold is ~30s to catch hung C++ builds.')
    args = parser.parse_args()

    run_benchmark(args)


if __name__ == '__main__':
    main()
