#!/usr/bin/env python3
"""
NASTRAN-95 Test Runner -- run built-in test cases, compare against baselines.

The reference .out files in benchmarks/NASTRAN-95/demoout/ were generated on
SUN Solaris (1995).  This runner compares against locally-generated baselines
by default, falling back to demoout/ when no local baseline exists.

Workflow:
  1. pypy3 run_tests.py --gen-baseline    # generate baselines once
  2. pypy3 run_tests.py                   # compare (local -> demoout fallback)
  3. pypy3 run_tests.py --demoout         # force demoout/ comparison

All output files land under build_test/nastran_fort/.
"""
import sys
import os
import subprocess
import argparse
import shutil
import time
import re
import difflib
from pathlib import Path
from typing import Optional
from concurrent.futures import ProcessPoolExecutor, as_completed

# Use the shared diff module for comparison
from diff import diff_files, normalize_lines

# -- Paths --
SKILL_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SKILL_DIR.parent.parent.parent
NASTRAN_SRC = PROJECT_ROOT / "benchmarks" / "NASTRAN-95"
NASTRAN_INP = NASTRAN_SRC / "inp"
NASTRAN_TEST = NASTRAN_SRC / "test"
NASTRAN_DEMOOUT = NASTRAN_SRC / "demoout"
BUILD_DIR = PROJECT_ROOT / "build_test" / "nastran_fort"
NASTRAN_BIN = BUILD_DIR / "mds" / "nastran"
BASELINES_DIR = BUILD_DIR / "baselines"
RESULTS_DIR = BUILD_DIR / "test_results"
NASTRAN_SH = NASTRAN_SRC / "bin" / "nastran.sh"

# -- Environment overrides (nastran.sh sets most vars; we set extras) --

# -- Colors --
G = "\033[32m"; R = "\033[31m"; Y = "\033[33m"; C = "\033[36m"; B = "\033[1m"; Z = "\033[0m"
def green(s):  return f"{G}{s}{Z}"
def red(s):    return f"{R}{s}{Z}"
def yellow(s): return f"{Y}{s}{Z}"
def cyan(s):   return f"{C}{s}{Z}"
def bold(s):   return f"{B}{s}{Z}"


# -- Helpers --

def discover_tests() -> list[dict]:
    tests: list[dict] = []
    sh_names: set[str] = set()

    # Collect .sh wrapper names first (they take priority over .inp)
    for sh_path in sorted(NASTRAN_INP.glob("*.sh")):
        name = sh_path.stem
        if name == "testrunner":
            continue
        sh_names.add(name)
        env_extra = _parse_sh_wrapper(sh_path)
        tests.append({"name": name, "type": "sh",
                       "source_dir": NASTRAN_INP, "env_extra": env_extra})

    # .inp tests — skip if a .sh wrapper already covers this name
    for inp_path in sorted(NASTRAN_INP.glob("*.inp")):
        name = inp_path.stem
        if name in sh_names:
            continue  # covered by .sh wrapper
        tests.append({"name": name, "type": "inp",
                       "source_dir": NASTRAN_INP, "env_extra": {}})

    # Tests from test/ directory
    for inp_path in sorted(NASTRAN_TEST.glob("*.inp")):
        tests.append({"name": inp_path.stem, "type": "inp",
                       "source_dir": NASTRAN_TEST, "env_extra": {}})
    return tests


def _parse_sh_wrapper(sh_path: Path) -> dict[str, str]:
    env = {}
    text = sh_path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        m = re.match(r'^export\s+(\w+)=(.+)$', line.strip())
        if m:
            env[m.group(1)] = m.group(2).strip('"\'')
    return env


def run_one_test(test: dict, verbose: bool = False,
                 gen_baseline: bool = False,
                 use_demoout: bool = False) -> dict:
    """Run a single NASTRAN test case.
    Returns: {name, status, diff_lines, elapsed, reason?}
      status: PASS | DIFF | FAIL | NO_BASELINE | SKIP
    """
    name = test["name"]
    source_dir = test["source_dir"]
    env_extra = test["env_extra"]

    work_dir = RESULTS_DIR / name
    work_dir.mkdir(parents=True, exist_ok=True)

    inp_file = f"{name}.inp"  # file passed to nastran.sh ($1)
    inp_stem = f"{name}"     # stem for output naming: nastran.sh -> FT06=$1.out -> <stem>.out
    inp_src = source_dir / inp_file
    # nastran.sh names outputs after $1 (e.g., $1.out). Create the input symlink
    # WITHOUT the .inp extension so FT06 becomes <name>.out, not <name>.inp.out.
    inp_dst = work_dir / inp_stem
    if not inp_dst.exists():
        if inp_src.exists():
            inp_dst.symlink_to(os.path.relpath(inp_src, work_dir))
        else:
            return {"name": name, "status": "SKIP", "diff_lines": 0,
                    "elapsed": 0.0, "reason": f"input not found: {inp_src}"}

    for key, val in env_extra.items():
        if val.endswith(".sof"):
            sof_src = source_dir / val
            sof_dst = work_dir / val
            if sof_src.exists() and not sof_dst.exists():
                sof_dst.symlink_to(os.path.relpath(sof_src, work_dir))

    # Use nastran.sh as the launcher — it handles all environment setup
    # (RFDIR, FT06, LOGNM, DBMEM, etc.) and finds the binary via the
    # symlink created by build_nastran95.py.
    launcher = str(NASTRAN_SH.resolve())
    if not os.path.isfile(launcher):
        return {"name": name, "status": "FAIL", "diff_lines": 0,
                "elapsed": 0.0, "reason": f"launcher not found: {launcher}"}

    # Build env overrides: SOF files from .sh wrappers
    # nastran.sh sets FT06/LOGNM/etc. from $1, so outputs are <name>.*
    env = os.environ.copy()
    if "SOF1" in env_extra:
        env["SOF1"] = env_extra["SOF1"]
    if "SOF2" in env_extra:
        env["SOF2"] = env_extra["SOF2"]

    # Run NASTRAN via the launcher script
    t0 = time.time()
    try:
        proc = subprocess.run(
            [launcher, inp_stem], cwd=str(work_dir), env=env,
            capture_output=True, text=True, timeout=120,
        )
    except subprocess.TimeoutExpired:
        return {"name": name, "status": "FAIL", "diff_lines": 0,
                "elapsed": time.time() - t0, "reason": "timeout (120s)"}
    elapsed = time.time() - t0

    if proc.returncode != 0:
        return {"name": name, "status": "FAIL", "diff_lines": 0,
                "elapsed": elapsed, "reason": f"exit code {proc.returncode}"}

    actual_out = work_dir / f"{name}.out"
    if not actual_out.exists():
        return {"name": name, "status": "FAIL", "diff_lines": 0,
                "elapsed": elapsed, "reason": "no output file produced"}

    # -- Baseline generation mode --
    if gen_baseline:
        BASELINES_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy2(actual_out, BASELINES_DIR / f"{name}.out")
        return {"name": name, "status": "BASELINED", "diff_lines": 0,
                "elapsed": elapsed, "ref_kind": "baseline"}

    # -- Choose reference source --
    # Priority: local baseline > demoout fallback > nothing
    baseline_out = BASELINES_DIR / f"{name}.out"
    demoout_out = NASTRAN_DEMOOUT / f"{name}.out"

    if use_demoout:
        # Force demoout comparison
        ref_out = demoout_out
        ref_kind = "demoout"
    elif baseline_out.exists():
        ref_out = baseline_out
        ref_kind = "baseline"
    elif demoout_out.exists():
        ref_out = demoout_out
        ref_kind = "demoout"
    else:
        return {"name": name, "status": "NO_REF", "diff_lines": 0,
                "elapsed": elapsed, "ref_kind": "none"}

    # -- Compare using shared diff logic --
    code = diff_files(actual_out, ref_out, quiet=True)
    if code == 0:
        return {"name": name, "status": "PASS", "diff_lines": 0,
                "elapsed": elapsed, "ref_kind": ref_kind}

    # Write diff for inspection (diff_files doesn't write files in quiet mode)
    ref_lines_norm = normalize_lines(ref_out.read_text(
        encoding="utf-8", errors="replace").splitlines())
    act_lines_norm = normalize_lines(actual_out.read_text(
        encoding="utf-8", errors="replace").splitlines())
    diff = list(difflib.unified_diff(
        ref_lines_norm, act_lines_norm,
        fromfile=f"{ref_kind}/{name}.out",
        tofile=f"test/{name}.out",
        lineterm="",
    ))
    (work_dir / f"{name}.diff").write_text("\n".join(diff))

    return {"name": name, "status": "DIFF", "diff_lines": len(diff),
            "elapsed": elapsed, "ref_kind": ref_kind}


# -- Main --

def main():
    p = argparse.ArgumentParser(
        description="NASTRAN-95 Test Runner",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Workflow:
  %(prog)s --gen-baseline    # Step 1: generate baselines (run once)
  %(prog)s                   # Step 2: compare (local baseline -> demoout fallback)
  %(prog)s --demoout         # Force compare against demoout/ (SUN Solaris refs)

Examples:
  %(prog)s d01011a                    # single test
  %(prog)s -j4                        # 4 parallel jobs
  %(prog)s --gen-baseline -j8         # generate all baselines
  %(prog)s --gen-baseline d01011a     # baseline a single test
        """,
    )
    p.add_argument("names", nargs="*", help="Test names (default: all)")
    p.add_argument("-j", "--jobs", type=int, default=1,
                   help="Parallel jobs (default: 1)")
    p.add_argument("--gen-baseline", action="store_true",
                   help="Generate baseline .out files from current run")
    p.add_argument("--demoout", action="store_true",
                   help="Compare against demoout/ instead of local baselines")
    p.add_argument("--verbose", "-v", action="store_true",
                   help="Show full NASTRAN output")
    args = p.parse_args()

    if not NASTRAN_BIN.is_file():
        print(red(f"NASTRAN binary not found: {NASTRAN_BIN}"))
        print("Build first: pypy3 .github/skills/nastran95-build/build_nastran95.py")
        sys.exit(1)

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    all_tests = discover_tests()
    if args.names:
        name_set = set(args.names)
        tests = [t for t in all_tests if t["name"] in name_set]
        if not tests:
            print(red(f"No tests matched: {args.names}"))
            sys.exit(1)
    else:
        tests = all_tests

    mode = "BASELINE" if args.gen_baseline else (
        "DEMOOUT" if args.demoout else "COMPARE (local -> demoout fallback)")
    ref_label = ("demoout/" if args.demoout else
                 f"baselines/ ({BASELINES_DIR}) + demoout/ fallback")
    print(f"{bold('Mode:')}   {mode}")
    print(f"{bold('Tests:')}  {len(tests)}")
    print(f"{bold('Binary:')} {NASTRAN_BIN}")
    print(f"{bold('Ref:')}    {ref_label}")
    print(f"{bold('Output:')} {RESULTS_DIR}\n")

    results: list[dict] = []
    t_start = time.time()

    if args.jobs > 1:
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            futures = {pool.submit(run_one_test, t, args.verbose,
                                    args.gen_baseline, args.demoout): t
                       for t in tests}
            for future in as_completed(futures):
                r = future.result()
                results.append(r)
                _print_result(r)
    else:
        for test in tests:
            r = run_one_test(test, args.verbose,
                             args.gen_baseline, args.demoout)
            results.append(r)
            _print_result(r)

    elapsed = time.time() - t_start

    results.sort(key=lambda r: r["name"])
    passed = [r for r in results if r["status"] == "PASS"]
    baselined = [r for r in results if r["status"] == "BASELINED"]
    diffed = [r for r in results if r["status"] == "DIFF"]
    failed = [r for r in results if r["status"] == "FAIL"]
    no_ref = [r for r in results if r["status"] == "NO_REF"]
    skipped = [r for r in results if r["status"] == "SKIP"]

    # Split DIFFs by reference source
    diff_baseline = [r for r in diffed if r.get("ref_kind") == "baseline"]
    diff_demoout = [r for r in diffed if r.get("ref_kind") == "demoout"]
    demoout_used = any(r.get("ref_kind") == "demoout" for r in results)

    parts = [f"{green(len(passed))} PASS"]
    if baselined:
        parts.append(f"{cyan(len(baselined))} BASELINED")
    if diff_baseline:
        parts.append(f"{yellow(len(diff_baseline))} DIFF(local)")
    if diff_demoout:
        parts.append(f"{yellow(len(diff_demoout))} DIFF(demoout)")
    if failed:
        parts.append(f"{red(len(failed))} FAIL")
    if no_ref:
        parts.append(f"{len(no_ref)} NO_REF")
    if skipped:
        parts.append(f"{len(skipped)} SKIP")

    print(f"\n{bold('=' * 60)}")
    print(f"{bold('Summary:')} {', '.join(parts)}  ({elapsed:.1f}s)")

    if demoout_used and not args.demoout:
        print(f"\n{yellow('Note: some tests compared against demoout/ (SUN Solaris references).')}")
        print(f"{yellow('Format differences are expected — run --gen-baseline to create local baselines.')}")

    if failed:
        print(f"\n{red(bold('Failures:'))}")
        for r in failed:
            print(f"  {red('X')} {r['name']}: {r.get('reason', 'unknown')}")

    if diff_baseline:
        print(f"\n{yellow(bold('Local baseline diffs (investigate):'))}")
        for r in diff_baseline:
            print(f"  {yellow('D')} {r['name']}: {r['diff_lines']} diff lines  "
                  f"({RESULTS_DIR / r['name'] / r['name']}.diff)")

    if diff_demoout and not args.demoout:
        print(f"\n{yellow('Demoout diffs (format differences, expected):')}")
        for r in diff_demoout[:10]:
            print(f"  {yellow('~')} {r['name']}: {r['diff_lines']} diff lines")
        if len(diff_demoout) > 10:
            print(f"  ... and {len(diff_demoout) - 10} more")

    # Write summary file
    summary_path = RESULTS_DIR / "summary.txt"
    with summary_path.open("w") as f:
        f.write(f"NASTRAN-95 Test Summary\n{'='*40}\n")
        f.write(f"Date: {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"Mode: {mode}\n")
        f.write(f"Total: {len(results)} | {', '.join(parts)}\n")
        f.write(f"Elapsed: {elapsed:.1f}s\n\n")
        marks = {"PASS": "PASS", "DIFF": "DIFF", "FAIL": "FAIL",
                 "BASELINED": "BASE", "NO_REF": "NOREF", "SKIP": "SKIP"}
        for r in results:
            mark = marks.get(r["status"], "?")
            ref = f" [{r.get('ref_kind', '?')}]" if r.get("ref_kind") else ""
            reason = f" -- {r['reason']}" if r.get("reason") else ""
            f.write(f"  [{mark}]{ref} {r['name']} ({r['elapsed']:.1f}s){reason}\n")

    if failed:
        sys.exit(1)


def _print_result(r: dict) -> None:
    marks = {"PASS": green("PASS"), "DIFF": yellow("DIFF"),
             "FAIL": red("FAIL"), "BASELINED": cyan("BASE"),
             "NO_REF": yellow("NOREF"),
             "SKIP": yellow("SKIP")}
    mark = marks.get(r["status"], "??")
    ref = f"[{r.get('ref_kind', '?')}]" if r.get("ref_kind") else ""
    reason = f" -- {r['reason']}" if r.get("reason") else ""
    print(f"  [{mark}] {ref} {r['name']:<20s} {r['elapsed']:5.1f}s{reason}")


if __name__ == "__main__":
    main()
