#!/usr/bin/env python3
"""
DeepF2C Test Runner — CMake-based test framework.

All build logic (conversion, Fortran compilation, C++ compilation) is handled by
CMake via test/CMakeLists.txt.  This script only:
  1. Calls cmake to configure
  2. Calls cmake --build to compile targets
  3. Runs executables and compares Fortran vs C++ output
  4. Writes detailed logs to build_test/test_run.log

Usage:
  python run.py                        # Run all tests
  python run.py <name> [<name> ...]    # Run specific tests
  python run.py -j4                    # Parallel build (4 jobs)
  python run.py --filter PATTERN       # Run tests matching pattern
  python run.py --run fort             # Only run Fortran version (print output)
  python run.py --run cpp              # Only run C++ version (print output)
  python run.py --clean                # Wipe build dir before running
"""

import sys, subprocess, shutil, argparse, time, json
from pathlib import Path
from dataclasses import dataclass
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))
TEST_DIR = PROJECT_ROOT / "test"
BUILD_DIR = PROJECT_ROOT / "build_test"
BLACKLIST_PATH = PROJECT_ROOT / "run_blacklist.json"

FORTRAN_EXTS = {".f", ".for", ".f77", ".f90", ".f95", ".f03", ".f08",
                ".F", ".FOR", ".F77", ".F90", ".F95", ".F03", ".F08"}

G = "\033[32m"; R = "\033[31m"; Y = "\033[33m"; C = "\033[36m"; B = "\033[1m"; Z = "\033[0m"
def green(s):  return f"{G}{s}{Z}"
def red(s):    return f"{R}{s}{Z}"
def yellow(s): return f"{Y}{s}{Z}"
def cyan(s):   return f"{C}{s}{Z}"
def bold(s):   return f"{B}{s}{Z}"


@dataclass
class TestCase:
    name: str
    fort_sources: list[Path]
    is_multi_file: bool = False

    @property
    def fort_target(self) -> str:
        return f"f2c_{self.name}_fortran"

    @property
    def cpp_target(self) -> str:
        return f"f2c_{self.name}_cpp"


@dataclass
class TestResult:
    name: str
    fort_ok: bool = False
    cpp_ok: bool = False
    match: Optional[bool] = None
    error: str = ""
    skip_reason: str = ""

    @property
    def skipped(self) -> bool:
        return bool(self.skip_reason)

    @property
    def passed(self) -> bool:
        return self.fort_ok and self.cpp_ok and self.match is True

    @property
    def icon(self) -> str:
        if self.skipped:          return yellow("SKIP")
        if self.passed:           return green("PASS")
        if self.match is False:   return red("DIFF")
        return yellow("FAIL")


# ── Blacklist ──────────────────────────────────────────────────

def load_blacklist() -> dict[str, set[str]]:
    if not BLACKLIST_PATH.exists():
        return {}
    with BLACKLIST_PATH.open() as f:
        raw = json.load(f)
    return {k: set(v) for k, v in raw.items()}


# ── Discovery ──────────────────────────────────────────────────

def discover_all_tests() -> list[TestCase]:
    tests: list[TestCase] = []
    seen: set[str] = set()

    for entry in sorted(TEST_DIR.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_dir():
            ff = sorted(p for p in entry.iterdir()
                       if p.is_file() and p.suffix.lower() in FORTRAN_EXTS)
            if ff:
                tests.append(TestCase(name=entry.name, fort_sources=ff, is_multi_file=True))
                seen.add(entry.name)
        elif entry.is_file() and entry.suffix.lower() in FORTRAN_EXTS:
            name = entry.stem
            if name not in seen:
                tests.append(TestCase(name=name, fort_sources=[entry], is_multi_file=False))
    return tests


def resolve_tests(args: list[str]) -> list[TestCase]:
    all_tests = discover_all_tests()
    by_name = {t.name: t for t in all_tests}
    if not args:
        return all_tests
    result = []
    for name in args:
        if name in by_name:
            result.append(by_name[name])
        else:
            print(f"{red('ERROR')}: test not found: {name}")
            print(f"  Available: {', '.join(sorted(by_name.keys()))}")
            sys.exit(1)
    return result


# ── CMake orchestration ────────────────────────────────────────

def _cmake(cmd: list[str], log) -> bool:
    """Run a cmake command, tee output to log.  Returns True on success."""
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.stdout.strip():
        log(p.stdout.strip())
    if p.stderr.strip():
        log(p.stderr.strip())
    return p.returncode == 0


def _build_targets(targets: list[str], jobs: int,
                   fort_exe_dir: Path, cpp_exe_dir: Path,
                   log) -> dict[str, bool]:
    """Build a list of cmake targets in one call (passing -k to make
    so individual failures don't abort the whole batch).  After the
    build, checks which executables actually landed on disk and returns
    a dict of {target_name: True/False}.
    """
    if not targets:
        return {}

    # cmake --build <dir> --target A B C -- -k
    batch = [
        "cmake", "--build", str(BUILD_DIR),
    ]
    if jobs > 1:
        batch.extend(["-j", str(jobs)])
    batch.extend(["--target"] + targets)
    batch.extend(["--", "-k"])   # keep-going (make)

    _cmake(batch, log)

    # Check which targets produced executables
    result: dict[str, bool] = {}
    for t in targets:
        result[t] = (fort_exe_dir / t).is_file() or (cpp_exe_dir / t).is_file()
    return result


# ── Run & Compare ──────────────────────────────────────────────

def run_exe(path: Path, timeout: int = 10) -> tuple[bool, str]:
    try:
        p = subprocess.run([str(path)], capture_output=True, text=True, timeout=timeout)
        return True, p.stdout
    except subprocess.TimeoutExpired:
        return False, "TIMEOUT"
    except Exception as e:
        return False, str(e)


def compare(fort: str, cpp: str) -> bool:
    fl = [l.rstrip() for l in fort.splitlines() if l.strip()]
    cl = [l.rstrip() for l in cpp.splitlines() if l.strip()]
    return fl == cl


# ── Main Runner ────────────────────────────────────────────────

def run_tests(tests: list[TestCase],
              parallel: int = 1, filter_pat: str = "",
              int8: bool = False, real8: bool = False,
              gfortran: bool = False,
              run_mode: str = "both") -> list[TestResult]:

    if filter_pat:
        tests = [t for t in tests if filter_pat.lower() in t.name.lower()]

    # ── Blacklist ──────────────────────────────────────────────
    blacklist = load_blacklist()
    bl_gfortran = blacklist.get("gfortran", set())
    bl_convert  = set(blacklist.get("convert", set())) | bl_gfortran
    bl_build    = blacklist.get("build", set())
    bl_diff     = blacklist.get("diff", set())

    fort_exe_dir = BUILD_DIR / "fort_exe"
    cpp_exe_dir  = BUILD_DIR / "cpp_exe"
    log_path     = BUILD_DIR / "test_run.log"
    results: list[TestResult] = []

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    log_fh = log_path.open("w", encoding="utf-8", buffering=1)

    def log_write(s: str = ""):
        log_fh.write(s + "\n")
        log_fh.flush()

    # ── Phase 1: CMake configure ───────────────────────────────
    print(f"\n{bold('Phase 1:')} CMake configure ...")
    log_write("Phase 1: CMake configure")
    log_write("=" * 60)

    cfg_cmd = [
        "cmake", "-S", str(TEST_DIR), "-B", str(BUILD_DIR),
        "-DCMAKE_BUILD_TYPE=Release",
    ]
    if int8:     cfg_cmd.append("-DINT8=ON")
    if real8:    cfg_cmd.append("-DREAL8=ON")
    if gfortran: cfg_cmd.append("-DGFORTRAN=ON")

    if not _cmake(cfg_cmd, log_write):
        print(f"  {red('CONFIGURE FAILED')} — see {log_path}")
        log_fh.close()
        return results
    print(f"  {green('✓')} Configure done\n")

    # ── Partition tests ────────────────────────────────────────
    skipped_convert = [t for t in tests if t.name in bl_convert]
    active          = [t for t in tests if t.name not in bl_convert]
    skipped_build   = [t for t in active if t.name in bl_build]
    build_tests     = [t for t in active if t.name not in bl_build]

    # Report skipped immediately
    for t in skipped_convert:
        r = TestResult(name=t.name, skip_reason="convert blacklist")
        results.append(r)
        print(f"  {r.icon} {cyan(t.name)} (convert skip)")
        log_write(f"  SKIP {t.name} (convert)")
    for t in skipped_build:
        r = TestResult(name=t.name, skip_reason="build blacklist")
        results.append(r)
        print(f"  {r.icon} {cyan(t.name)} (build skip)")
        log_write(f"  SKIP {t.name} (build)")

    # ── Phase 2: CMake build ───────────────────────────────────
    n_build = len(build_tests)
    print(f"{bold('Phase 2:')} CMake build ({n_build} tests)")
    log_write(f"\nPhase 2: CMake build ({n_build} tests)")
    log_write("=" * 60)

    # Determine which targets to build
    need_convert = run_mode in ("both", "cpp")
    need_fortran = run_mode in ("both", "fort")
    need_cpp     = run_mode in ("both", "cpp")

    if need_convert and build_tests:
        ct = [f"f2c_{t.name}_convert" for t in build_tests]
        print(f"  Converting Fortran → C++  ({len(ct)} targets) ...")
        log_write("--- convert ---")
        _build_targets(ct, parallel, fort_exe_dir, cpp_exe_dir, log_write)

    if need_fortran and build_tests:
        ft = [f"f2c_{t.name}_fortran" for t in build_tests]
        print(f"  Building Fortran executables  ({len(ft)} targets) ...")
        log_write("--- fortran ---")
        okmap = _build_targets(ft, parallel, fort_exe_dir, cpp_exe_dir, log_write)
        n_ok = sum(1 for v in okmap.values() if v)
        print(f"  {green('✓')} {n_ok}/{len(ft)} built")

    if need_cpp and build_tests:
        cpt = [f"f2c_{t.name}_cpp" for t in build_tests]
        print(f"  Building C++ executables  ({len(cpt)} targets) ...")
        log_write("--- cpp ---")
        okmap = _build_targets(cpt, parallel, fort_exe_dir, cpp_exe_dir, log_write)
        n_ok = sum(1 for v in okmap.values() if v)
        print(f"  {green('✓')} {n_ok}/{len(cpt)} built")

    print()

    # ── Phase 3: Run & compare ─────────────────────────────────
    if run_mode in ("fort", "cpp"):
        label = "Fortran" if run_mode == "fort" else "C++"
        exe_dir = fort_exe_dir if run_mode == "fort" else cpp_exe_dir
        target_suffix = "_fortran" if run_mode == "fort" else "_cpp"

        print(f"{bold('Phase 3:')} Running {label} version ...")
        log_write(f"\nPhase 3: Running {label} version")
        log_write("=" * 60)

        for t in build_tests:
            exe = exe_dir / f"f2c_{t.name}{target_suffix}"
            if exe.is_file():
                _, out = run_exe(exe)
                print(f"  {cyan('── ' + t.name + ' ──')}")
                print(out, end="")
                log_write(f"  {t.name}")
                log_write(out)
            else:
                print(f"  {red('✗')} {t.name} — exe missing")
                log_write(f"  MISS {t.name}")
        log_fh.close()
        return results

    # both mode
    print(f"{bold('Phase 3:')} Running & comparing ...")
    log_write(f"\nPhase 3: Running & comparing")
    log_write("=" * 60)

    for t in build_tests:
        r = TestResult(name=t.name)

        if t.name in bl_diff:
            r.skip_reason = "diff blacklist"
            results.append(r)
            print(f"  {r.icon} {cyan(t.name)}")
            log_write(f"  SKIP {t.name} (diff)")
            continue

        fe = fort_exe_dir / t.fort_target
        ce = cpp_exe_dir  / t.cpp_target

        if not fe.is_file():
            r.error = "fort exe missing"
            results.append(r)
            print(f"  {r.icon} {t.name} — {r.error}")
            log_write(f"  {t.name} — {r.error}")
            continue
        if not ce.is_file():
            r.error = "cpp exe missing"
            results.append(r)
            print(f"  {r.icon} {t.name} — {r.error}")
            log_write(f"  {t.name} — {r.error}")
            continue

        r.fort_ok, fo = run_exe(fe)
        r.cpp_ok,  co = run_exe(ce)
        r.match = compare(fo, co)

        print(f"  {r.icon} {t.name}", end="")
        if r.match:
            print()
            log_write(f"  PASS {t.name}")
        elif r.match is False:
            print(f" — {red('output differs')}")
            log_write(f"  DIFF {t.name}")
            if not r.fort_ok: log_write(f"    Fortran run error: {fo}")
            if not r.cpp_ok:  log_write(f"    C++ run error: {co}")

            fl = fo.strip().splitlines() if fo.strip() else ["(empty)"]
            cl = co.strip().splitlines() if co.strip() else ["(empty)"]
            max_lines = max(len(fl), len(cl))
            log_write("  --- side-by-side ---")
            log_write(f"  {'Fortran'.ljust(30)} │ {'C++'}")
            log_write(f"  {'-' * 65}")
            for i in range(max_lines):
                fli = fl[i].rstrip() if i < len(fl) else ""
                cli = cl[i].rstrip() if i < len(cl) else ""
                if fli == cli:
                    log_write(f"  {fli.ljust(30)} │ {cli}")
                else:
                    log_write(f"  ✗ {fli.ljust(28)} │ ✗ {cli}")
            log_write(f"  {'-' * 65}")
            log_write()
        else:
            print(f" — {yellow(r.error)}")
            log_write(f"  FAIL {t.name} — {r.error}")
            if not r.fort_ok: log_write(f"    Fortran run error: {fo}")
            if not r.cpp_ok:  log_write(f"    C++ run error: {co}")

        results.append(r)

    log_fh.close()
    return results


def print_summary(results: list[TestResult], elapsed: float):
    total   = len(results)
    skipped = sum(1 for r in results if r.skipped)
    passed  = sum(1 for r in results if r.passed)
    diff    = sum(1 for r in results if r.match is False)
    fail    = total - passed - diff - skipped
    log_path = BUILD_DIR / "test_run.log"

    print(f"\n{bold('=' * 55)}")
    print(f"  {bold('Results')}  ({elapsed:.1f}s)")
    print(f"{'=' * 55}")
    print(f"  Total:   {total}")
    if skipped:
        print(f"  {yellow('SKIP')}:    {skipped}")
    print(f"  {green('PASS')}:    {passed}")
    print(f"  {red('DIFF')}:    {diff}")
    print(f"  {yellow('FAIL')}:    {fail}")
    print(f"{'=' * 55}")

    if fail + diff > 0:
        print(f"\n  Failing:")
        for r in results:
            if not r.passed and not r.skipped:
                t = "DIFF" if r.match is False else "FAIL"
                print(f"    {red(t):6s} {r.name}")
    print(f"\n  Detailed log: {log_path}")


# ── CLI ────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(description="DeepF2C Test Runner (CMake-based)")
    p.add_argument("names", nargs="*", help="Test names to run (default: all)")
    p.add_argument("-j", "--jobs", type=int, default=1, help="Parallel build jobs")
    p.add_argument("--filter", default="", help="Filter tests by name substring")
    p.add_argument("--clean", action="store_true", help="Delete build dir before running")
    p.add_argument("--keep", action="store_true", default=True,
                   help="Keep build dir after running (default)")
    p.add_argument("--int8", action="store_true",
                   help="INTEGER is 8 bytes (-fdefault-integer-8)")
    p.add_argument("--real8", action="store_true",
                   help="REAL is 8 bytes (-fdefault-real-8)")
    p.add_argument("--gfortran", action="store_true",
                   help="Use _ suffix convention (gfortran compat)")
    p.add_argument("--run", choices=["both", "fort", "cpp"], default="both",
                   help="both=compare, fort=print Fortran output, cpp=print C++ output")
    args = p.parse_args()

    if args.clean and BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)

    tests = resolve_tests(args.names)
    if args.filter:
        tests = [t for t in tests if args.filter.lower() in t.name.lower()]

    if not tests:
        print("No tests found.")
        return

    single = sum(1 for t in tests if not t.is_multi_file)
    multi  = sum(1 for t in tests if t.is_multi_file)
    print(f"{bold('DeepF2C Test Runner (CMake)')}")
    print(f"Tests: {len(tests)} ({single} single-file, {multi} multi-file)")
    print(f"Build: CMake  |  Compilers: gfortran + g++")

    t0 = time.time()
    results = run_tests(tests, parallel=args.jobs,
                        int8=args.int8, real8=args.real8,
                        gfortran=args.gfortran, run_mode=args.run)
    elapsed = time.time() - t0
    print_summary(results, elapsed)

    if not args.keep and BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)

    if any(not r.passed for r in results):
        sys.exit(1)


if __name__ == "__main__":
    main()
