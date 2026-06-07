#!/usr/bin/env python3
"""
DeepF2C Test Runner — CMake-based test framework.

Test discovery:
  - test/<name>.f              → single-file test → f2c_<name>_fortran / f2c_<name>_cpp
  - test/<name>/  (directory)  → multi-file test  → f2c_<name>_fortran / f2c_<name>_cpp
    (directory must contain at least one .f file)

For each test:
  1. Fortran target: compile original .f files with gfortran → run → capture stdout
  2. C++ target:     run deepf2c pipeline on all .f files → compile with g++ → run → capture stdout
  3. Compare both outputs — must be IDENTICAL

Usage:
  python run.py                        # Run all tests
  python run.py <name> [<name> ...]    # Run specific tests
  python run.py -v                     # Verbose: show diff on failure
  python run.py -j4                    # Parallel build (4 jobs)
  python run.py --filter PATTERN       # Run tests matching pattern
"""

import sys, os, subprocess, shutil, difflib, argparse, time
from dataclasses import dataclass
from typing import Optional

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PROJECT_ROOT)
TEST_DIR = os.path.join(PROJECT_ROOT, "test")
BUILD_DIR = os.path.join(PROJECT_ROOT, "build_test")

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
    """A single test case (file or directory)."""
    name: str
    fort_sources: list[str]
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
    diff_text: str = ""
    error: str = ""

    @property
    def passed(self) -> bool:
        return self.fort_ok and self.cpp_ok and self.match is True

    @property
    def icon(self) -> str:
        if self.passed:           return green("PASS")
        if self.match is False:   return red("DIFF")
        return yellow("FAIL")


# ── Discovery ──────────────────────────────────────────────────

def _find_fortran_files(directory: str) -> list[str]:
    """Find Fortran source files in a directory (non-recursive)."""
    result = []
    for fn in sorted(os.listdir(directory)):
        fp = os.path.join(directory, fn)
        if os.path.isfile(fp) and os.path.splitext(fn)[1].lower() in FORTRAN_EXTS:
            result.append(fp)
    return result


def discover_all_tests() -> list[TestCase]:
    """Discover all test cases in test/."""
    tests: list[TestCase] = []
    seen: set[str] = set()

    for entry in sorted(os.listdir(TEST_DIR)):
        ep = os.path.join(TEST_DIR, entry)
        if entry.startswith("."):
            continue

        if os.path.isdir(ep):
            ff = _find_fortran_files(ep)
            if ff:
                tests.append(TestCase(name=entry, fort_sources=sorted(ff), is_multi_file=True))
                seen.add(entry)
        else:
            ext = os.path.splitext(entry)[1].lower()
            if ext in FORTRAN_EXTS:
                name = os.path.splitext(entry)[0]
                if name not in seen:
                    tests.append(TestCase(name=name, fort_sources=[ep], is_multi_file=False))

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


# ── Pipeline ───────────────────────────────────────────────────

def run_pipeline(test: TestCase, work_dir: str, gen_dir: str,
                 int8: bool = False, real8: bool = False,
                 gfortran: bool = False) -> bool:
    """Convert all Fortran files in a test to C++."""
    pipe = os.path.join(PROJECT_ROOT, "deepf2c", "pipeline.py")
    ok = 0
    for fp in test.fort_sources:
        base = os.path.splitext(os.path.basename(fp))[0]
        cpp = os.path.join(gen_dir, f"{base}.cpp")
        try:
            cmd = [sys.executable, pipe, fp,
                 "--work-dir", work_dir, "--output-dir", gen_dir, "--force"]
            if int8:
                cmd.append("--int8")
            if real8:
                cmd.append("--real8")
            if gfortran:
                cmd.append("--gfortran")
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if p.returncode == 0 and os.path.exists(cpp):
                ok += 1
        except Exception:
            pass
    return ok == len(test.fort_sources)


# ── CMake ──────────────────────────────────────────────────────

def _cpp_sources(test: TestCase, gen_dir: str) -> list[str]:
    srcs = []
    for fp in test.fort_sources:
        base = os.path.splitext(os.path.basename(fp))[0]
        cpp = os.path.join(gen_dir, f"{base}.cpp")
        if os.path.exists(cpp):
            srcs.append(cpp)
    common = os.path.join(gen_dir, "common_blocks.cpp")
    if os.path.exists(common):
        srcs.append(common)
    return srcs


def generate_cmake(tests: list[TestCase], gen_dir: str,
                   fort_dir: str, cpp_dir: str,
                   int8: bool = False, real8: bool = False) -> str:
    fort_flags = '-std=legacy'
    if int8:
        fort_flags += ' -fdefault-integer-8'
    if real8:
        fort_flags += ' -fdefault-real-8'
    lines = [
        "cmake_minimum_required(VERSION 3.16)",
        "project(deepf2c_tests LANGUAGES C CXX Fortran)",
        "",
        "set(CMAKE_CXX_STANDARD 17)",
        f'set(CMAKE_Fortran_FLAGS "{fort_flags}")',
        'set(CMAKE_RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")',
        "",
        f'set(FORT_DIR "{fort_dir}")',
        f'set(CPP_DIR "{cpp_dir}")',
        f'set(GEN_DIR "{gen_dir}")',
        "",
    ]
    for t in tests:
        tag = " (multi-file)" if t.is_multi_file else ""
        lines.append(f"# ── Test: {t.name}{tag}")
        fs = " ".join(f'"{s}"' for s in t.fort_sources)
        lines.append(f"add_executable({t.fort_target} {fs})")
        lines.append(f"set_target_properties({t.fort_target} PROPERTIES RUNTIME_OUTPUT_DIRECTORY \"{fort_dir}\")")
        lines.append("")
        cs = _cpp_sources(t, gen_dir)
        if cs:
            cpp_str = " ".join(f'"{s}"' for s in cs)
            lines.append(f"add_executable({t.cpp_target} {cpp_str})")
            lines.append(f"target_include_directories({t.cpp_target} PRIVATE \"{gen_dir}\")")
            lines.append(f"target_link_libraries({t.cpp_target} m)")
            lines.append(f"set_target_properties({t.cpp_target} PROPERTIES RUNTIME_OUTPUT_DIRECTORY \"{cpp_dir}\")")
            lines.append("")

    path = os.path.join(BUILD_DIR, "CMakeLists.txt")
    os.makedirs(BUILD_DIR, exist_ok=True)
    with open(path, "w") as f:
        f.write("\n".join(lines))
    return path


def build_cmake(jobs: int = 1) -> bool:
    p = subprocess.run(["cmake", "-S", BUILD_DIR, "-B", BUILD_DIR,
                        "-DCMAKE_BUILD_TYPE=Release"],
                       capture_output=True, text=True)
    if p.returncode != 0:
        print(f"  cmake: {p.stderr[:500]}")
        return False
    p = subprocess.run(["cmake", "--build", BUILD_DIR, "--parallel", str(jobs)],
                       capture_output=True, text=True)
    if p.returncode != 0:
        for l in p.stderr.splitlines():
            if "error:" in l.lower():
                print(f"  {l.strip()}")
        return False
    return True


# ── Run & Compare ──────────────────────────────────────────────

def run_exe(path: str, timeout: int = 10) -> tuple[bool, str]:
    try:
        p = subprocess.run([path], capture_output=True, text=True, timeout=timeout)
        return True, p.stdout
    except subprocess.TimeoutExpired:
        return False, "TIMEOUT"
    except Exception as e:
        return False, str(e)


def compare(fort: str, cpp: str) -> tuple[bool, str]:
    fl = [l.rstrip() for l in fort.splitlines() if l.strip()]
    cl = [l.rstrip() for l in cpp.splitlines() if l.strip()]
    if fl == cl:
        return True, ""
    diff = difflib.unified_diff(fl, cl, fromfile="fortran", tofile="c++", lineterm="")
    return False, "\n".join(diff)


# ── Main Runner ────────────────────────────────────────────────

def run_tests(tests: list[TestCase], verbose: bool = False,
              parallel: int = 1, filter_pat: str = "",
              int8: bool = False, real8: bool = False,
              gfortran: bool = False,
              run_mode: str = "both") -> list[TestResult]:
    if filter_pat:
        tests = [t for t in tests if filter_pat.lower() in t.name.lower()]

    gen_dir = os.path.join(BUILD_DIR, "generated")
    fort_dir = os.path.join(BUILD_DIR, "fort_exe")
    cpp_dir = os.path.join(BUILD_DIR, "cpp_exe")
    pipe_work = os.path.join(BUILD_DIR, ".f2c_work")
    results = []

    # Phase 1
    print(f"\n{bold('Phase 1:')} Converting Fortran → C++ ({len(tests)} tests)")
    conv_ok = 0
    for t in tests:
        ok = run_pipeline(t, pipe_work, gen_dir, int8=int8, real8=real8, gfortran=gfortran)
        tag = green("✓") if ok else red("✗")
        extra = " [multi]" if t.is_multi_file else ""
        print(f"  {tag} {cyan(t.name)}{extra}")
        if ok: conv_ok += 1
    print(f"  Done: {conv_ok}/{len(tests)}\n")

    # Phase 2
    print(f"{bold('Phase 2:')} Building with CMake ...")
    generate_cmake(tests, gen_dir, fort_dir, cpp_dir, int8=int8, real8=real8)
    ok = build_cmake(parallel)
    print(f"  Build: {'OK' if ok else red('FAILED')}\n")

    # Phase 3
    if run_mode in ("fort", "cpp"):
        print(f"{bold('Phase 3:')} Running {run_mode} version ...")
        for t in tests:
            fe = os.path.join(fort_dir, t.fort_target)
            ce = os.path.join(cpp_dir, t.cpp_target)
            exe = fe if run_mode == "fort" else ce
            label = "Fortran" if run_mode == "fort" else "C++"
            if not os.path.isfile(exe):
                print(f"  {red('✗')} {t.name} — {label} exe missing")
                continue
            ok, out = run_exe(exe)
            if ok:
                print(f"  {cyan('── ' + label + ' output ──')}")
                print(out, end="")
            else:
                print(f"  {red('✗')} {t.name} — {out}")
        return results

    print(f"{bold('Phase 3:')} Running & comparing ...")
    for t in tests:
        r = TestResult(name=t.name)
        fe = os.path.join(fort_dir, t.fort_target)
        ce = os.path.join(cpp_dir, t.cpp_target)

        if not os.path.isfile(fe):
            r.error = "fort exe missing"
            results.append(r)
            print(f"  {r.icon} {t.name} — {r.error}")
            continue
        if not os.path.isfile(ce):
            r.error = "cpp exe missing"
            results.append(r)
            print(f"  {r.icon} {t.name} — {r.error}")
            continue

        r.fort_ok, fo = run_exe(fe)
        r.cpp_ok, co = run_exe(ce)
        r.match, r.diff_text = compare(fo, co)

        print(f"  {r.icon} {t.name}", end="")
        if r.match:
            print()
        elif r.match is False:
            print(f" — {red('output differs')}")
        else:
            print(f" — {yellow(r.error)}")

        # Verbose: show both outputs side by side
        if verbose:
            fl = fo.strip().splitlines() if fo.strip() else ["(empty)"]
            cl = co.strip().splitlines() if co.strip() else ["(empty)"]
            max_lines = max(len(fl), len(cl))
            print(f"    {cyan('─' * 65)}")
            print(f"    {bold('Fortran'.ljust(30))} │ {bold('C++')}")
            print(f"    {cyan('─' * 65)}")
            for i in range(max_lines):
                f_line = fl[i].rstrip() if i < len(fl) else ""
                c_line = cl[i].rstrip() if i < len(cl) else ""
                marker = "  " if f_line == c_line else "✗ "
                if r.match:
                    print(f"    {f_line.ljust(30)} │ {c_line}")
                else:
                    print(f"    {marker}{f_line.ljust(28)} │ {marker}{c_line}")
            print(f"    {cyan('─' * 65)}")

        results.append(r)
    return results


def print_summary(results: list[TestResult], elapsed: float):
    total = len(results)
    passed = sum(1 for r in results if r.passed)
    diff = sum(1 for r in results if r.match is False)
    fail = total - passed - diff
    print(f"\n{bold('=' * 55)}")
    print(f"  {bold('Results')}  ({elapsed:.1f}s)")
    print(f"{'=' * 55}")
    print(f"  Total:   {total}")
    print(f"  {green('PASS')}:    {passed}")
    print(f"  {red('DIFF')}:    {diff}")
    print(f"  {yellow('FAIL')}:    {fail}")
    print(f"{'=' * 55}")
    if fail + diff > 0:
        print(f"\n  Failing:")
        for r in results:
            if not r.passed:
                t = "DIFF" if r.match is False else "FAIL"
                print(f"    {red(t):6s} {r.name}")


# ── CLI ────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(description="DeepF2C Test Runner")
    p.add_argument("names", nargs="*", help="Test names")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("-j", "--jobs", type=int, default=1)
    p.add_argument("--filter", default="")
    p.add_argument("--clean", default=False, action="store_true")
    p.add_argument("--keep", default=True, action="store_true")
    p.add_argument("--int8", action="store_true", help="INTEGER is 8 bytes (Fortran -i8)")
    p.add_argument("--real8", action="store_true", help="REAL is 8 bytes (Fortran -r8)")
    p.add_argument("--gfortran", action="store_true", help="Use _ suffix (gfortran compatibility)")
    p.add_argument("--run", choices=["both", "fort", "cpp"], default="both",
                   help="Which version to run: both (compare), fort (print Fortran output), cpp (print C++ output)")
    args = p.parse_args()

    if args.clean and os.path.exists(BUILD_DIR):
        shutil.rmtree(BUILD_DIR)

    tests = resolve_tests(args.names)
    if args.filter:
        tests = [t for t in tests if args.filter.lower() in t.name.lower()]

    if not tests:
        print("No tests found.")
        return

    single = sum(1 for t in tests if not t.is_multi_file)
    multi = sum(1 for t in tests if t.is_multi_file)
    print(f"{bold('DeepF2C Test Runner')}")
    print(f"Tests: {len(tests)} ({single} single-file, {multi} multi-file)")
    print(f"Build: CMake  |  Compilers: gfortran + g++\n")

    t0 = time.time()
    results = run_tests(tests, verbose=args.verbose, parallel=args.jobs,
                        int8=args.int8, real8=args.real8,
                        gfortran=args.gfortran,
                        run_mode=args.run)
    elapsed = time.time() - t0
    print_summary(results, elapsed)

    if not args.keep and os.path.exists(BUILD_DIR):
        shutil.rmtree(BUILD_DIR)

    if any(not r.passed for r in results):
        sys.exit(1)


if __name__ == "__main__":
    main()
