#!/usr/bin/env python3
"""
NASTRAN-95 Benchmark Runner (standalone)
=========================================
Fully self-contained — does NOT rely on the original testrunner.sh.
Runs `mds/nastran` directly with proper environment variables.

Usage:
    python3 run_benchmarks.py [--nastran-dir benchmarks/NASTRAN-95] [--output-dir .]
"""

import argparse
import difflib
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class TestResult:
    name: str
    status: str
    runtime_sec: float
    output_file: Optional[Path] = None
    ref_file: Optional[Path] = None
    diff_lines: List[str] = field(default_factory=list)
    error_msg: str = ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def info(msg: str) -> None:
    print(f"  [INFO] {msg}")


def warn(msg: str) -> None:
    print(f"  [WARN] {msg}")


def run_cmd(cmd, cwd, timeout=600, label=""):
    desc = f" [{label}]" if label else ""
    print(f"  [CMD]{desc} {' '.join(cmd)}")
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), capture_output=True, text=True,
            timeout=timeout
        )
        if proc.returncode != 0:
            err = proc.stderr.strip()
            if err:
                for line in err.splitlines()[:10]:
                    print(f"    {line}")
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "TIMEOUT"
    except FileNotFoundError as e:
        return -2, "", f"Not found: {e}"


def strip_trailing_whitespace(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.splitlines())


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def ensure_built(nastran_dir: Path) -> bool:
    """Build NASTRAN-95 if executable missing."""
    exe = nastran_dir / "mds" / "nastran"
    if exe.is_file() and os.access(str(exe), os.X_OK):
        info(f"Executable ready: {exe}")
        return True

    info("Building NASTRAN-95 from scratch ...")
    if not (nastran_dir / "configure").is_file():
        for cmd in [["aclocal"], ["automake", "--add-missing"], ["autoconf"]]:
            rc, _, err = run_cmd(cmd, cwd=nastran_dir, label=cmd[0])
            if rc != 0:
                warn(f"Failed: {cmd[0]}: {err}")
                return False

    rc, _, err = run_cmd(["./configure"], cwd=nastran_dir, label="configure")
    if rc != 0:
        warn(f"configure failed: {err}")
        return False

    ncores = os.cpu_count() or 2
    rc, _, err = run_cmd(["make", f"-j{ncores}"], cwd=nastran_dir,
                         timeout=900, label="make")
    if rc != 0:
        warn(f"make failed: {err}")
        return False

    size = exe.stat().st_size
    info(f"Build OK — {exe} ({size/1024:.0f} KB)")
    return True


# ---------------------------------------------------------------------------
# Test discovery
# ---------------------------------------------------------------------------

def discover_tests(nastran_dir: Path) -> List[Path]:
    """Discover all test cases from inp/ and test/ directories."""
    tests: List[Path] = []

    for subdir in ["inp", "test"]:
        d = nastran_dir / subdir
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if f.name.startswith(".") or f.name == "testrunner.sh":
                continue
            if f.suffix in (".inp", ".bdf", ".sh"):
                tests.append(f)

    return tests


def parse_sh_wrapper(sh_path: Path) -> Tuple[Dict[str, str], Optional[str]]:
    """
    Parse a .sh wrapper script to extract:
    1. Environment variables (e.g., SOF1=windmill.sof)
    2. The target .inp filename passed to testrunner.sh

    Returns (env_vars, inp_filename).
    """
    text = sh_path.read_text()
    env: Dict[str, str] = {}
    inp_file = None

    for line in text.splitlines():
        line = line.strip()
        m = re.match(r'^export\s+(\w+)=(.*)', line)
        if m:
            env[m.group(1)] = m.group(2).strip()
        m = re.match(r'^\.?/testrunner\.sh\s+(.+)', line)
        if m:
            inp_file = m.group(1).strip()

    return env, inp_file


# ---------------------------------------------------------------------------
# Environment setup
# ---------------------------------------------------------------------------

def build_env_for_test(
    test_file: Path,
    nastran_dir: Path,
    sh_env: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """
    Build the complete environment for running mds/nastran on a test case.
    All file paths are relative to nastran_dir.
    """
    rel = test_file.relative_to(nastran_dir)
    parent = str(rel.parent)  # "inp" or "test"
    stem = test_file.stem     # e.g. "d01011a"

    # Determine the actual .inp input file
    if test_file.suffix == ".sh" and sh_env:
        inp_name = sh_env.get("_INP_FILE", f"{stem}.inp")
    else:
        inp_name = f"{stem}.inp"

    env = {
        "FT05": f"{parent}/{inp_name}",
        "FT06": f"{parent}/{stem}.inp.out",
        "NPTPNM": f"{parent}/{stem}.inp.nptp",
        "PLTNM": f"{parent}/{stem}.inp.plt2",
        "PUNCHNM": f"{parent}/{stem}.inp.pnh",
        "OUT11": f"{parent}/{stem}.inp.out11",
        "IN12": f"{parent}/{stem}.inp.plt",
        "LOGNM": f"{parent}/{stem}.inp.log",
        "RFDIR": "rf",
        "SOF1": f"{parent}/{stem}.inp.sof1",
        "SOF2": f"{parent}/{stem}.inp.sof2",
        "DICTNM": "none",
        "FTN11": "none",
        "FTN12": "none",
        "FTN13": "none",
        "FTN14": "none",
        "FTN15": f"{parent}/{stem}.inp.out15",
        "FTN16": "none",
        "FTN17": "none",
        "FTN18": "none",
        "FTN19": "none",
        "FTN20": "none",
        "FTN21": "none",
        "FTN22": "none",
        "FTN23": "none",
        "DBMEM": "14000000",
        "OCMEM": "14000000",
        "DIRCTY": "/tmp",
    }

    # Apply overrides from .sh wrapper
    if sh_env:
        for k, v in sh_env.items():
            if k == "_INP_FILE":
                continue
            # If the value is a bare filename (no path), prefix with parent dir
            if v and "/" not in v and not v.startswith("$"):
                env[k] = f"{parent}/{v}"
            else:
                env[k] = v

    return env


# ---------------------------------------------------------------------------
# Test execution
# ---------------------------------------------------------------------------

def run_single_test(
    test_file: Path,
    nastran_dir: Path,
    timeout: int = 300,
) -> TestResult:
    """
    Run a single test case by executing mds/nastran directly.
    Returns a TestResult with comparison against demoout/ reference.
    """
    name = test_file.name
    t0 = time.time()
    result = TestResult(name=name, status="ERROR", runtime_sec=0.0)

    # Parse .sh wrapper if applicable
    sh_env = None
    if test_file.suffix == ".sh":
        env_vars, inp_file = parse_sh_wrapper(test_file)
        if inp_file:
            env_vars["_INP_FILE"] = inp_file
        sh_env = env_vars

    # Build environment
    proc_env = os.environ.copy()
    proc_env.update(build_env_for_test(test_file, nastran_dir, sh_env))

    # Verify nastran executable
    exe = nastran_dir / "mds" / "nastran"
    if not exe.is_file():
        result.error_msg = "mds/nastran not found"
        return result

    # Run
    try:
        proc = subprocess.run(
            [str(exe)], cwd=str(nastran_dir), env=proc_env,
            capture_output=True, text=True, timeout=timeout,
        )
        result.runtime_sec = time.time() - t0
    except subprocess.TimeoutExpired:
        result.runtime_sec = time.time() - t0
        result.status = "ERROR"
        result.error_msg = f"TIMEOUT ({timeout}s)"
        return result
    except Exception as e:
        result.runtime_sec = time.time() - t0
        result.status = "ERROR"
        result.error_msg = str(e)
        return result

    # Locate output file
    ft06 = proc_env.get("FT06", "")
    output_file = nastran_dir / ft06 if ft06 else None
    if output_file and output_file.is_file():
        result.output_file = output_file
    else:
        # Fallback searches
        for cand in [
            nastran_dir / "inp" / f"{test_file.stem}.inp.out",
            nastran_dir / "test" / f"{test_file.stem}.inp.out",
        ]:
            if cand.is_file():
                result.output_file = cand
                break

    # Locate reference file in demoout/
    ref_name = f"{test_file.stem}.out"
    ref_candidates = [
        nastran_dir / "demoout" / ref_name,
    ]
    for rc in ref_candidates:
        if rc.is_file():
            result.ref_file = rc
            break

    # Compare output vs reference
    if result.output_file and result.ref_file:
        out_text = result.output_file.read_text(errors="replace")
        ref_text = result.ref_file.read_text(errors="replace")
        out_norm = strip_trailing_whitespace(out_text)
        ref_norm = strip_trailing_whitespace(ref_text)

        if out_norm == ref_norm:
            result.status = "PASS"
        else:
            diff = difflib.unified_diff(
                ref_norm.splitlines(), out_norm.splitlines(),
                fromfile=str(result.ref_file),
                tofile=str(result.output_file),
                lineterm="",
            )
            result.diff_lines = list(diff)
            if len(result.diff_lines) > 50:
                result.diff_lines = result.diff_lines[:50]
                result.diff_lines.append("... (diff truncated)")
            result.status = "FAIL"
    elif result.output_file and not result.ref_file:
        result.status = "ERROR"
        result.error_msg = f"No reference file (expected: {ref_name})"
    elif not result.output_file:
        if proc.returncode == 0:
            result.status = "PASS"
        else:
            result.status = "ERROR"
            result.error_msg = f"Exit code {proc.returncode}, no output"

    return result


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

def generate_summary(results: List[TestResult], nastran_dir: Path,
                     output_dir: Path) -> Path:
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    total = len(results)
    passed = sum(1 for r in results if r.status == "PASS")
    failed = sum(1 for r in results if r.status == "FAIL")
    errors = sum(1 for r in results if r.status == "ERROR")

    report = output_dir / "nastran95-benchmark-report.log"
    lines: List[str] = []

    def w(s=""):
        lines.append(s)

    w("=" * 78)
    w("  NASTRAN-95 Benchmark Report")
    w("=" * 78)
    w(f"  Timestamp:     {timestamp}")
    w(f"  NASTRAN dir:   {nastran_dir.resolve()}")
    w(f"  Executable:    {nastran_dir / 'mds' / 'nastran'}")
    w(f"  Total tests:   {total}")
    w(f"  Passed:        {passed}")
    w(f"  Failed:        {failed}")
    w(f"  Errors:        {errors}")
    w(f"  Pass rate:     {passed/total*100:.1f}%" if total else
      "  Pass rate:     N/A")
    w()

    if results:
        w("-" * 78)
        w(f"  {'Test':40s} {'Status':8s} {'Time':8s}  Notes")
        w("-" * 78)
        for r in results:
            notes = ""
            if r.status == "FAIL":
                notes = f"diff: {len(r.diff_lines)} lines"
            elif r.status == "ERROR":
                notes = r.error_msg[:60]
            w(f"  {r.name:40s} {r.status:8s} {r.runtime_sec:.1f}s  {notes}")
        w("-" * 78)
    w()

    failures = [r for r in results if r.status in ("FAIL", "ERROR")]
    if failures:
        w("=" * 78)
        w("  Failure Details")
        w("=" * 78)
        for r in failures:
            w()
            w(f"  --- {r.name} ({r.status}) ---")
            w(f"  Runtime: {r.runtime_sec:.1f}s")
            if r.error_msg:
                w(f"  Error: {r.error_msg}")
            if r.diff_lines:
                w()
                for dl in r.diff_lines:
                    w(f"  {dl}")
        w()

    w("=" * 78)
    w("  End of Report")
    w("=" * 78)

    report.write_text("\n".join(lines) + "\n")
    info(f"Report: {report}")
    return report


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="NASTRAN-95 Benchmark Runner")
    parser.add_argument("--nastran-dir", default="benchmarks/NASTRAN-95",
                        help="NASTRAN-95 directory")
    parser.add_argument("--output-dir", default=".",
                        help="Report output directory")
    parser.add_argument("--skip-build", action="store_true",
                        help="Skip build check")
    parser.add_argument("--test", nargs="*",
                        help="Run specific test(s) only")
    args = parser.parse_args()

    nastran_dir = Path(args.nastran_dir).resolve()
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 78)
    print("  NASTRAN-95 Benchmark Runner")
    print("=" * 78)

    # Step 1: Build
    if not args.skip_build:
        print("\n--- Step 1: Build ---")
        if not ensure_built(nastran_dir):
            print("  ERROR: Build failed. Aborting.")
            return 1
    else:
        info("Skipping build")

    # Step 2: Discover tests
    print("\n--- Step 2: Discover tests ---")
    tests = discover_tests(nastran_dir)
    if args.test:
        tests = [t for t in tests if t.name in args.test]
        for name in args.test:
            if not any(t.name == name for t in tests):
                warn(f"Test not found: {name}")
    print(f"  Found {len(tests)} test(s)")

    if not tests:
        warn("No tests to run.")
        return 0

    # Step 3: Run all tests
    print("\n--- Step 3: Run tests ---")
    results: List[TestResult] = []
    for i, test_file in enumerate(tests, 1):
        print(f"\n  [{i}/{len(tests)}] {test_file.name} ...", end="", flush=True)
        result = run_single_test(test_file, nastran_dir)
        results.append(result)
        icon = {"PASS": "\033[32mPASS\033[0m",
                "FAIL": "\033[31mFAIL\033[0m",
                "ERROR": "\033[33mERROR\033[0m"}.get(result.status, result.status)
        print(f" {icon}  ({result.runtime_sec:.1f}s)")

    # Step 4: Summary
    print("\n--- Step 4: Summary ---")
    report_path = generate_summary(results, nastran_dir, output_dir)

    passed = sum(1 for r in results if r.status == "PASS")
    failed = sum(1 for r in results if r.status == "FAIL")
    errors = sum(1 for r in results if r.status == "ERROR")

    print(f"\n  Total: {len(results)}  |  "
          f"PASS: {passed}  |  FAIL: {failed}  |  ERROR: {errors}")
    print(f"  Report: {report_path}")

    return 1 if (failed + errors) > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
