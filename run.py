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
  python run.py -j4                    # Parallel build (4 jobs)
  python run.py --filter PATTERN       # Run tests matching pattern

  Detailed diffs and outputs are always written to build_test/test_run.log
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
    """A single test case (file or directory)."""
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
    skip_reason: str = ""    # non-empty → skipped due to blacklist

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
    """Load blacklist JSON → {category: {test_names}}."""
    if not BLACKLIST_PATH.exists():
        return {}
    with BLACKLIST_PATH.open() as f:
        raw = json.load(f)
    return {k: set(v) for k, v in raw.items()}


# ── Discovery ──────────────────────────────────────────────────

def discover_all_tests() -> list[TestCase]:
    """Discover all test cases in test/."""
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


# ── File link/copy helper ──────────────────────────────────────

def _link_or_copy(src: Path, dst: Path):
    """Try to symlink src→dst, fall back to copy."""
    try:
        dst.symlink_to(src.resolve())
    except OSError:
        shutil.copy2(str(src), str(dst))


# ── Pipeline ───────────────────────────────────────────────────

def run_pipeline(test: TestCase, work_dir: Path, gen_dir: Path,
                 int8: bool = False, real8: bool = False,
                 gfortran: bool = False) -> tuple[bool, str]:
    """Convert all Fortran files in a test to C++. Returns (success, error_message)."""
    pipe = PROJECT_ROOT / "deepf2c" / "pipeline.py"
    ok = 0
    errors = []
    for fp in test.fort_sources:
        cpp = gen_dir / f"{fp.stem}.cpp"
        try:
            cmd = [sys.executable, str(pipe), str(fp),
                   "--work-dir", str(work_dir), "--output-dir", str(gen_dir), "--force"]
            if int8:    cmd.append("--int8")
            if real8:   cmd.append("--real8")
            if gfortran: cmd.append("--gfortran")
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if p.returncode == 0 and cpp.exists():
                ok += 1
                _link_or_copy(fp, gen_dir / fp.name)
            else:
                err = p.stderr.strip() or p.stdout.strip() or f"exit code {p.returncode}"
                errors.append(f"{fp}: {err[:500]}")
        except subprocess.TimeoutExpired:
            errors.append(f"{fp}: TIMEOUT (120s)")
        except Exception as e:
            errors.append(f"{fp}: {e}")
    if errors:
        return False, "\n".join(errors)
    return True, ""


# ── CMake ──────────────────────────────────────────────────────

def _cpp_sources(test: TestCase, gen_dir: Path) -> list[Path]:
    srcs = []
    for fp in test.fort_sources:
        cpp = gen_dir / f"{fp.stem}.cpp"
        if cpp.exists():
            srcs.append(cpp)
    common = gen_dir / "common_blocks.cpp"
    if common.exists():
        srcs.append(common)
    return srcs


def generate_cmake(tests: list[TestCase], gen_dir: Path,
                   fort_dir: Path, cpp_dir: Path,
                   int8: bool = False, real8: bool = False) -> Path:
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

    cmake_path = BUILD_DIR / "CMakeLists.txt"
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    cmake_path.write_text("\n".join(lines) + "\n")
    return cmake_path


def build_cmake() -> tuple[bool, str]:
    p = subprocess.run(["cmake", "-S", str(BUILD_DIR), "-B", str(BUILD_DIR),
                        "-DCMAKE_BUILD_TYPE=Release"],
                       capture_output=True, text=True)
    if p.returncode != 0:
        print(f"  cmake: {p.stderr[:500]}")
        return False, p.stderr.strip() or p.stdout.strip()
    return True, ""


def build_target(target: str) -> tuple[bool, str]:
    """Build a single CMake target. Returns (success, error_output)."""
    p = subprocess.run(["cmake", "--build", str(BUILD_DIR), "--target", target],
                       capture_output=True, text=True)
    if p.returncode != 0:
        err_lines = [l.strip() for l in p.stderr.splitlines() if "error:" in l.lower()]
        return False, "\n".join(err_lines) if err_lines else p.stderr.strip()[:1000]
    return True, ""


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
    """Return True if Fortran and C++ stripped outputs match."""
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

    blacklist = load_blacklist()
    bl_convert = blacklist.get("convert", set())
    bl_gfortran = blacklist.get("gfortran", set())
    bl_convert.update(bl_gfortran)  # gfortran blacklist implies convert blacklist
    bl_build = blacklist.get("build", set())
    bl_diff = blacklist.get("diff", set())

    gen_dir = BUILD_DIR / "generated"
    fort_dir = BUILD_DIR / "fort_exe"
    cpp_dir = BUILD_DIR / "cpp_exe"
    pipe_work = BUILD_DIR / ".f2c_work"
    log_path = BUILD_DIR / "test_run.log"
    results: list[TestResult] = []

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    log = log_path.open("w", encoding="utf-8", buffering=1)

    def log_write(s: str = ""):
        log.write(s + "\n")
        log.flush()

    # Phase 1
    skipped_convert = [t for t in tests if t.name in bl_convert]
    active = [t for t in tests if t.name not in bl_convert]
    print(f"\n{bold('Phase 1:')} Converting Fortran → C++ ({len(tests)} tests, {len(skipped_convert)} skipped)")
    log_write(f"Phase 1: Converting Fortran → C++ ({len(tests)} tests, {len(skipped_convert)} skipped)")
    log_write("=" * 60)
    for t in skipped_convert:
        r = TestResult(name=t.name, skip_reason="convert blacklist")
        results.append(r)
        print(f"  {r.icon} {cyan(t.name)}")
        log_write(f"  SKIP {t.name} (convert)")
    conv_ok = 0
    conv_passed = set()
    for t in active:
        ok, err = run_pipeline(t, pipe_work, gen_dir, int8=int8, real8=real8, gfortran=gfortran)
        tag = green("✓") if ok else red("✗")
        extra = " [multi]" if t.is_multi_file else ""
        print(f"  {tag} {cyan(t.name)}{extra}")
        log_write(f"  {'OK' if ok else 'FAIL'} {t.name}{extra}")
        if not ok and err:
            log_write(f"    {err}")
        if ok:
            conv_ok += 1
            conv_passed.add(t.name)
    print(f"  Done: {conv_ok}/{len(active)}\n")
    log_write(f"  Done: {conv_ok}/{len(active)}")
    log_write()

    # Phase 2
    print(f"{bold('Phase 2:')} Building with CMake ...")
    # Only include tests that passed conversion and not in build blacklist
    skipped_build = [t for t in active if t.name in conv_passed and t.name in bl_build]
    build_tests = [t for t in active if t.name in conv_passed and t.name not in bl_build]
    # Tests that failed conversion: we already logged them in Phase 1
    failed_conv = [t for t in active if t.name not in conv_passed]
    for t in failed_conv:
        log_write(f"  SKIP {t.name} (conversion failed)")
    generate_cmake(build_tests, gen_dir, fort_dir, cpp_dir, int8=int8, real8=real8)
    ok, build_err = build_cmake()
    if not ok:
        print(f"  Build: {red('CONFIGURE FAILED')}\n")
        log_write(f"Phase 2: CMake configure FAILED")
        log_write(build_err)
        log.close()
        return results

    log_write(f"Phase 2: Building targets ...")
    log_write("=" * 60)
    for t in skipped_build:
        r = next((r for r in results if r.name == t.name), None)
        if r is None:
            r = TestResult(name=t.name, skip_reason="build blacklist")
            results.append(r)
        else:
            r.skip_reason = "build blacklist"
        print(f"  {r.icon} {cyan(t.name)}")
        log_write(f"  SKIP {t.name} (build)")
    build_ok = 0
    build_fail = 0
    build_passed = set()
    for t in build_tests:
        # Build Fortran target
        fok, ferr = build_target(t.fort_target)
        # Build C++ target
        cok, cerr = build_target(t.cpp_target)
        if fok and cok:
            tag = green("✓")
            build_ok += 1
            build_passed.add(t.name)
            log_write(f"  OK {t.name}")
        else:
            tag = red("✗")
            build_fail += 1
            parts = []
            if not fok: parts.append(f"fort: {ferr[:200]}" if ferr else "fort: build failed")
            if not cok: parts.append(f"cpp: {cerr[:200]}" if cerr else "cpp: build failed")
            log_write(f"  FAIL {t.name} — {'; '.join(parts)}")
        extra = " [multi]" if t.is_multi_file else ""
        print(f"  {tag} {cyan(t.name)}{extra}")
    print(f"  Done: {build_ok} built, {build_fail} failed, {len(skipped_build)} skipped\n")
    log_write(f"  Done: {build_ok} built, {build_fail} failed, {len(skipped_build)} skipped")
    log_write()

    # Phase 3
    if run_mode in ("fort", "cpp"):
        print(f"{bold('Phase 3:')} Running {run_mode} version ...")
        log_write(f"Phase 3: Running {run_mode} version ...")
        log_write("=" * 60)
        for t in build_tests:
            if t.name not in build_passed:
                continue
            fe = fort_dir / t.fort_target
            ce = cpp_dir / t.cpp_target
            exe = fe if run_mode == "fort" else ce
            label = "Fortran" if run_mode == "fort" else "C++"
            if t.name in bl_diff:
                r = TestResult(name=t.name, skip_reason="diff blacklist")
                results.append(r)
                print(f"  {r.icon} {cyan(t.name)}")
                log_write(f"  SKIP {t.name} (diff)")
                continue
            if not exe.is_file():
                print(f"  {red('✗')} {t.name} — {label} exe missing")
                log_write(f"  FAIL {t.name} — {label} exe missing")
                continue
            ok, out = run_exe(exe)
            if ok:
                print(f"  {cyan('── ' + label + ' output ──')}")
                print(out, end="")
                log_write(f"  OK {t.name}")
                log_write(out)
            else:
                print(f"  {red('✗')} {t.name} — {out}")
                log_write(f"  FAIL {t.name} — {out}")
        log.close()
        return results

    print(f"{bold('Phase 3:')} Running & comparing ...")
    log_write(f"Phase 3: Running & comparing ...")
    log_write("=" * 60)
    skipped_diff = 0
    for t in build_tests:
        if t.name not in build_passed:
            continue
        r = TestResult(name=t.name)
        if t.name in bl_diff:
            r.skip_reason = "diff blacklist"
            results.append(r)
            skipped_diff += 1
            print(f"  {r.icon} {cyan(t.name)}")
            log_write(f"  SKIP {t.name} (diff)")
            continue

        fe = fort_dir / t.fort_target
        ce = cpp_dir / t.cpp_target

        if not fe.is_file():
            r.error = "fort exe missing"
            results.append(r)
            print(f"  {r.icon} {t.name} — {r.error}")
            log_write(f"  {r.name} — {r.error}")
            continue
        if not ce.is_file():
            r.error = "cpp exe missing"
            results.append(r)
            print(f"  {r.icon} {t.name} — {r.error}")
            log_write(f"  {r.name} — {r.error}")
            continue

        r.fort_ok, fo = run_exe(fe)
        r.cpp_ok, co = run_exe(ce)
        r.match = compare(fo, co)

        print(f"  {r.icon} {t.name}", end="")
        if r.match:
            print()
            log_write(f"  PASS {t.name}")
        elif r.match is False:
            print(f" — {red('output differs')}")
            log_write(f"  DIFF {t.name}")
            if not r.fort_ok:
                log_write(f"    Fortran run error: {fo}")
            if not r.cpp_ok:
                log_write(f"    C++ run error: {co}")

            # Side-by-side comparison
            fl = fo.strip().splitlines() if fo.strip() else ["(empty)"]
            cl = co.strip().splitlines() if co.strip() else ["(empty)"]
            max_lines = max(len(fl), len(cl))
            log_write(f"  --- side-by-side ---")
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
            if not r.fort_ok:
                log_write(f"    Fortran run error: {fo}")
            if not r.cpp_ok:
                log_write(f"    C++ run error: {co}")

        results.append(r)
    log.close()
    return results


def print_summary(results: list[TestResult], elapsed: float):
    total = len(results)
    skipped = sum(1 for r in results if r.skipped)
    passed = sum(1 for r in results if r.passed)
    diff = sum(1 for r in results if r.match is False)
    fail = total - passed - diff - skipped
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
    p = argparse.ArgumentParser(description="DeepF2C Test Runner")
    p.add_argument("names", nargs="*", help="Test names")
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

    if args.clean and BUILD_DIR.exists():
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
    results = run_tests(tests, parallel=args.jobs,
                        int8=args.int8, real8=args.real8,
                        gfortran=args.gfortran,
                        run_mode=args.run)
    elapsed = time.time() - t0
    print_summary(results, elapsed)

    if not args.keep and BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)

    if any(not r.passed for r in results):
        sys.exit(1)


if __name__ == "__main__":
    main()
