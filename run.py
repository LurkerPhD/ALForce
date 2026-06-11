#!/usr/bin/env python3
"""
DeepF2C Test Runner — Hybrid Python / CMake test framework.

Workflow:
  Phase 1 — CMake configure         (test/CMakeLists.txt)
  Phase 2 — Build Fortran           (gfortran, via cmake --build)
  Phase 3 — Convert Fortran → C++   (run_pipeline.py, only for Fortran-OK tests)
  Phase 4 — Build C++               (g++, only for converted tests)
  Phase 5 — Run & compare           (executables, managed by run.py)

Usage:
  python run.py                        # Run all tests, all phases
  python run.py <name> [<name> ...]    # Run specific tests
  python run.py -j4                    # Parallel build (4 jobs)
  python run.py --filter PATTERN       # Run tests matching pattern
  python run.py --run fort             # Only run Fortran version (print output)
  python run.py --run cpp              # Only run C++ version (print output)
  python run.py --clean                # Wipe build dir before running
  python run.py --phases 1,2,3         # Only run configure + fort_build + convert
  python run.py --phases 5             # Only run & compare (skip build)
"""

import sys, subprocess, shutil, argparse, time, json
from datetime import datetime
from pathlib import Path
from dataclasses import dataclass
from typing import Optional
import os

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


def _deploy_artifacts(output_dir: Path, fort_sources: list[Path]):
    """After conversion: symlink runtime headers and original .f source(s)."""
    runtime_src = PROJECT_ROOT / "deepf2c" / "runtime"
    runtime_dst = output_dir / "runtime"
    if runtime_src.is_dir():
        if runtime_dst.is_dir() and not runtime_dst.is_symlink():
            shutil.rmtree(runtime_dst)
        elif runtime_dst.is_symlink():
            runtime_dst.unlink()
        try:
            os.symlink(os.path.abspath(str(runtime_src)), str(runtime_dst))
        except OSError:
            shutil.copytree(str(runtime_src), str(runtime_dst))
    for src in fort_sources:
        if src.is_file():
            dst_link = output_dir / src.name
            if not dst_link.exists():
                try:
                    os.symlink(os.path.abspath(str(src)), str(dst_link))
                except OSError:
                    pass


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

def _cmake(cmd: list[str]) -> tuple[bool, list[str]]:
    """Run a cmake command. Returns (success, output_lines)."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, bufsize=1)
    lines = []
    for line in p.stdout:
        line = line.rstrip()
        if line:
            lines.append(line)
    p.wait()
    return p.returncode == 0, lines


def _build_targets(targets: list[str], jobs: int,
                   fort_exe_dir: Path, cpp_exe_dir: Path,
                   log, *, start: int = 1) -> dict[str, bool]:
    """Build cmake targets one at a time.  Each `cmake --build` call
    gets `-jN` when `jobs > 1` so a single target's source files
    compile in parallel.

    Returns a dict of {target_name: True/False}.
    """
    n = len(targets)
    w = len(str(n))
    result: dict[str, bool] = {}

    for i, t in enumerate(targets, start=start):
        print(f"    [{i:>{w}}/{n}] {cyan(t)} ...", end=" ", flush=True)

        cmd = ["cmake", "--build", str(BUILD_DIR)]
        if jobs > 1:
            cmd.extend(["-j", str(jobs)])
        cmd.extend(["--target", t])
        ok, lines = _cmake(cmd)

        exe_ok = (fort_exe_dir / t).is_file() or (cpp_exe_dir / t).is_file()
        result[t] = ok and exe_ok

        print(f"{green('✓') if result[t] else red('FAIL')}")
        if result[t]:
            log(f"  ✓ {t}")
        else:
            log(f"  BUILD FAILED: {t}")
            for line in lines:
                log(f"    {line}")

    return result


# ── Run & Compare ──────────────────────────────────────────────

def run_exe(path: Path, timeout: int = 10) -> tuple[bool, str]:
    try:
        p = subprocess.run([str(path)], cwd = BUILD_DIR.as_posix(),
                          capture_output=True, text=True, timeout=timeout,
                          stdin=subprocess.DEVNULL)
        return True, p.stdout
    except subprocess.TimeoutExpired:
        return False, "TIMEOUT"
    except Exception as e:
        return False, str(e)


def _normalize_number(s: str) -> str:
    """Try to parse as number and return normalized scientific notation."""
    try:
        # Handle Fortran double-precision format
        val = float(s.replace('D', 'E').replace('d', 'e'))
        # Return with consistent precision
        return f"{val:.15g}"
    except ValueError:
        return s

def _normalize_line(line: str) -> str:
    """Normalize a line for comparison: normalize numbers to canonical form."""
    import re
    line = line.rstrip()
    # Split by whitespace and normalize each token that looks like a number
    tokens = line.split()
    normalized = []
    for tok in tokens:
        # Check if token looks like a number (Fortran or C++ format)
        if re.match(r'^[+\-]?(\d+\.?\d*|\d*\.?\d+)([EDed][+\-]?\d+)?\.*$', tok):
            try:
                val = float(tok.replace('D', 'E').replace('d', 'e'))
                normalized.append(f"{val:.15g}")
            except ValueError:
                normalized.append(tok)
        else:
            normalized.append(tok)
    return ' '.join(normalized)

def compare(fort: str, cpp: str) -> bool:
    fl = [_normalize_line(l) for l in fort.splitlines() if l.strip()]
    cl = [_normalize_line(l) for l in cpp.splitlines() if l.strip()]
    return fl == cl


# ── Main Runner ────────────────────────────────────────────────

def run_tests(tests: list[TestCase],
              parallel: int = 1, filter_pat: str = "",
              int8: bool = False, real8: bool = False,
              gfortran: bool = False,
              run_mode: str = "both",
              phases: set[int] | None = None) -> tuple[list[TestResult], dict]:

    if filter_pat:
        tests = [t for t in tests if filter_pat.lower() in t.name.lower()]

    if phases is None:
        phases = {1, 2, 3, 4, 5}

    phase_stats: dict[str, dict] = {}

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
        ts = datetime.now().strftime("%H:%M:%S")
        log_fh.write(f"[{ts}] {s}\n")
        log_fh.flush()

    # ── Phase 1: CMake configure ───────────────────────────────
    if 1 in phases:
        print(f"\n{bold('Phase 1:')} CMake configure ...")
        log_write("Phase 1: CMake configure")
        log_write("=" * 60)

        cfg_cmd = [
            "cmake", "-S", str(TEST_DIR), "-B", str(BUILD_DIR),
            "-DCMAKE_BUILD_TYPE=Debug",
        ]
        if int8:     cfg_cmd.append("-DINT8=ON")
        if real8:    cfg_cmd.append("-DREAL8=ON")
        if gfortran: cfg_cmd.append("-DGFORTRAN=ON")

        # print(f"  cmake command: {" ".join(cfg_cmd)}\n")
        t_phase = time.time()
        cfg_ok, cfg_lines = _cmake(cfg_cmd)
        if not cfg_ok:
            print(f"  {red('CONFIGURE FAILED')} — see {log_path}")
            log_write(f"  CONFIGURE FAILED")
            for line in cfg_lines:
                log_write(f"    {line}")
            log_fh.close()
            return results, phase_stats
        phase_stats["1_configure"] = {
            "total": 1, "ok": 1, "fail": 0, "skip": 0, "diff": 0,
            "time": time.time() - t_phase}
        print(f"  {green('✓')} Configure done\n")
    else:
        log_write(f"\nPhase 1: SKIPPED (--phases excludes 1)")
        print(f"{bold('Phase 1:')} {yellow('SKIPPED')}")

    # ── Partition tests ────────────────────────────────────────
    skipped_convert = [t for t in tests if t.name in bl_convert]
    active          = [t for t in tests if t.name not in bl_convert]
    skipped_build   = [t for t in active if t.name in bl_build]
    build_tests     = [t for t in active if t.name not in bl_build]

    # Accumulated skips — propagate from phase 1 downwards
    skip_reasons: dict[str, str] = {}

    for t in skipped_convert:
        skip_reasons[t.name] = "convert blacklist"
        results.append(TestResult(name=t.name, skip_reason="convert blacklist"))
    for t in skipped_build:
        skip_reasons[t.name] = "build blacklist"
        results.append(TestResult(name=t.name, skip_reason="build blacklist"))

    # ── Phase 2: Fortran build ─────────────────────────────────
    need_fortran = run_mode in ("both", "fort")
    need_cpp     = run_mode in ("both", "cpp")
    need_convert = run_mode in ("both", "cpp")
    fortran_ok: set[str] = set()
    converted_ok: set[str] = set()

    n_build = len(build_tests)

    if 2 in phases:
        print(f"{bold('Phase 2:')} Build Fortran executables ({n_build} tests)")
        log_write(f"\nPhase 2: Fortran build ({n_build} tests)")
        log_write("=" * 60)

        # Report Phase 1 skips at top of Phase 2
        for t in skipped_convert:
            print(f"  {yellow('SKIP')} {cyan(t.name)} (convert blacklist)")
        for t in skipped_build:
            print(f"  {yellow('SKIP')} {cyan(t.name)} (build blacklist)")

        if need_fortran and build_tests:
            t_phase = time.time()
            ft = [f"f2c_{t.name}_fortran" for t in build_tests]
            ft_ok = _build_targets(ft, parallel, fort_exe_dir, cpp_exe_dir, log_write)
            fortran_ok = {t.removeprefix("f2c_").removesuffix("_fortran") for t, ok in ft_ok.items() if ok}
            n_fok = len(fortran_ok)
            n_ffail = n_build - n_fok
            n_fskip = len(tests) - n_build
            phase_stats["2_fortran"] = {
                "total": n_build, "ok": n_fok, "fail": n_ffail, "skip": n_fskip,
                "time": time.time() - t_phase}
            parts = [f"{green(str(n_fok))} built"]
            if n_ffail: parts.append(f"{red(str(n_ffail))} failed")
            if n_fskip: parts.append(f"{yellow(str(n_fskip))} skipped")
            print(f"  {', '.join(parts)}  (total: {len(tests)})")
        print()
    else:
        # Phase skipped — assume all fortran already built
        fortran_ok = {t.name for t in build_tests}
        log_write(f"\nPhase 2: SKIPPED (--phases excludes 2)")
        print(f"{bold('Phase 2:')} {yellow('SKIPPED')}")

    # ── Phase 3: Convert (only for tests where Fortran built) ──
    # Fortran build failures propagate as skips
    for t in build_tests:
        if t.name not in fortran_ok:
            skip_reasons[t.name] = "fortran build failed"

    convert_tests = [t for t in build_tests if t.name not in skip_reasons]

    if 3 in phases and need_convert and convert_tests:
        t_phase_3 = time.time()
        n_conv = len(convert_tests)
        wc = len(str(n_conv))
        print(f"{bold('Phase 3:')} Convert Fortran → C++ ({n_conv} tests)")
        log_write(f"\nPhase 3: Convert ({n_conv} tests)")
        log_write("=" * 60)

        # Report accumulated skips at top
        for t in tests:
            reason = skip_reasons.get(t.name)
            if reason:
                print(f"  {yellow('SKIP')} {cyan(t.name)} ({reason})")
                log_write(f"  SKIP {t.name} ({reason})")
                if t.name not in {r.name for r in results}:
                    results.append(TestResult(name=t.name, skip_reason=reason))

        _pipe_env = {**os.environ, "PYTHONUNBUFFERED": "1"}

        from concurrent.futures import ThreadPoolExecutor, as_completed
        import threading

        def _build_cmd(tc: TestCase) -> list[str]:
            cmd = [sys.executable, str(PROJECT_ROOT / "run_pipeline.py")]
            cmd.extend(str(s) for s in tc.fort_sources)
            cmd.extend(["--work-dir",   str(BUILD_DIR / "work" / tc.name)])
            cmd.extend(["--output-dir", str(BUILD_DIR / "gen" / tc.name)])
            cmd.append("--force")
            if int8:     cmd.append("--int8")
            if real8:    cmd.append("--real8")
            if gfortran: cmd.append("--gfortran")
            return cmd

        def _convert_one(tc: TestCase) -> tuple[str, bool, list[str]]:
            try:
                p = subprocess.run(_build_cmd(tc), capture_output=True, text=True,
                                   timeout=120, env=_pipe_env)
                lines = [l.rstrip() for l in p.stdout.splitlines() if l.strip()]
                return tc.name, p.returncode == 0, lines
            except subprocess.TimeoutExpired:
                return tc.name, False, ["TIMEOUT (120s)"]

        if parallel <= 1 or n_conv <= 1:
            for i, tc in enumerate(convert_tests, 1):
                print(f"    [{i:>{wc}}/{n_conv}] {cyan(tc.name)} ...", end=" ", flush=True)

                try:
                    p = subprocess.run(_build_cmd(tc), capture_output=True, text=True,
                                       timeout=120, env=_pipe_env)
                    if p.returncode == 0:
                        converted_ok.add(tc.name)
                        _deploy_artifacts(BUILD_DIR / "gen" / tc.name, tc.fort_sources)
                        print(f"{green('✓')}")
                        log_write(f"  PASS {tc.name}")
                    else:
                        print(f"{red('FAIL')}")
                        log_write(f"  CONVERT FAILED: {tc.name}")
                        for line in p.stdout.splitlines():
                            line = line.rstrip()
                            if line:
                                log_write(f"    {line}")
                        for line in p.stderr.splitlines():
                            line = line.rstrip()
                            if line:
                                log_write(f"    [stderr] {line}")
                except subprocess.TimeoutExpired:
                    print(f"{red('TIMEOUT')}")
                    log_write(f"  CONVERT TIMEOUT (120s): {tc.name}")
        else:
            log_lock = threading.Lock()
            done = 0
            with ThreadPoolExecutor(max_workers=parallel) as pool:
                futures = {pool.submit(_convert_one, tc): tc for tc in convert_tests}
                for f in as_completed(futures):
                    name, ok, lines = f.result()
                    done += 1
                    if ok:
                        converted_ok.add(name)
                        _tc = next((t for t in convert_tests if t.name == name), None)
                        if _tc:
                            _deploy_artifacts(BUILD_DIR / "gen" / name, _tc.fort_sources)
                    print(f"    [{done:>{wc}}/{n_conv}] {cyan(name)} ... "
                          f"{green('✓') if ok else red('FAIL')}")
                    if ok:
                        with log_lock:
                            log_write(f"  PASS {name}")
                    else:
                        with log_lock:
                            log_write(f"  CONVERT FAILED: {name}")
                            for line in lines:
                                log_write(f"    {line}")
        n_cok = len(converted_ok)
        n_cfail = n_conv - n_cok
        n_cskip = len(tests) - n_conv
        # Record time after Phase 3 completes (t_phase was set before the phase)
        phase_stats["3_convert"] = {
            "total": n_conv, "ok": n_cok, "fail": n_cfail, "skip": n_cskip,
            "time": time.time() - t_phase_3}
        parts = [f"{green(str(n_cok))} converted"]
        if n_cfail: parts.append(f"{red(str(n_cfail))} failed")
        if n_cskip: parts.append(f"{yellow(str(n_cskip))} skipped")
        print(f"  {', '.join(parts)}  (total: {len(tests)})")
        print()
    elif 3 not in phases:
        # Phase skipped — assume all already converted
        converted_ok = {t.name for t in build_tests if t.name not in skip_reasons}
        log_write(f"\nPhase 3: SKIPPED (--phases excludes 3)")
        print(f"{bold('Phase 3:')} {yellow('SKIPPED')}")

    # ── Phase 4: C++ build (only for tests that converted) ─────
    # Conversion failures propagate as skips
    for t in build_tests:
        if t.name not in converted_ok:
            skip_reasons[t.name] = "convert failed"

    cpp_tests = [t for t in build_tests if t.name not in skip_reasons]

    if 4 in phases and need_cpp and cpp_tests:
        cpt = [f"f2c_{t.name}_cpp" for t in cpp_tests]
        print(f"{bold('Phase 4:')} Build C++ executables ({len(cpt)} tests)")
        log_write(f"\nPhase 4: C++ build ({len(cpt)} tests)")
        log_write("=" * 60)

        # Skips from prior phases — show at top
        for t in tests:
            reason = skip_reasons.get(t.name)
            if reason:
                print(f"  {yellow('SKIP')} {cyan(t.name)} ({reason})")
                log_write(f"  SKIP {t.name} ({reason})")
                if t.name not in {r.name for r in results}:
                    results.append(TestResult(name=t.name, skip_reason=reason))

        t_phase = time.time()
        cpp_ok = _build_targets(cpt, parallel, fort_exe_dir, cpp_exe_dir, log_write)
        n_cok = sum(1 for v in cpp_ok.values() if v)
        n_cfail = len(cpt) - n_cok
        n_cppskip = len(tests) - len(cpt)
        phase_stats["4_cpp"] = {
            "total": len(cpt), "ok": n_cok, "fail": n_cfail, "skip": n_cppskip,
            "time": time.time() - t_phase}
        parts = [f"{green(str(n_cok))} built"]
        if n_cfail: parts.append(f"{red(str(n_cfail))} failed")
        if n_cppskip: parts.append(f"{yellow(str(n_cppskip))} skipped")
        print(f"  {', '.join(parts)}  (total: {len(tests)})")
        print()
    elif 4 not in phases:
        log_write(f"\nPhase 4: SKIPPED (--phases excludes 4)")
        print(f"{bold('Phase 4:')} {yellow('SKIPPED')}")

    # ── Phase 5: Run & compare ─────────────────────────────────
    if 5 not in phases:
        log_write(f"\nPhase 5: SKIPPED (--phases excludes 5)")
        print(f"{bold('Phase 5:')} {yellow('SKIPPED')}")
        log_fh.close()
        return results, phase_stats

    # ── Phase 5: Run & compare ─────────────────────────────────
    if run_mode in ("fort", "cpp"):
        label = "Fortran" if run_mode == "fort" else "C++"
        exe_dir = fort_exe_dir if run_mode == "fort" else cpp_exe_dir
        target_suffix = "_fortran" if run_mode == "fort" else "_cpp"

        print(f"{bold('Phase 5:')} Running {label} version ...")
        log_write(f"\nPhase 5: Running {label} version")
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
        return results, phase_stats

    # Both mode — collect all skips first
    phase5_skip_reasons: dict[str, str] = {}

    # Prior-phase skips (all tests, not just build_tests)
    for t in tests:
        reason = skip_reasons.get(t.name)
        if reason:
            phase5_skip_reasons[t.name] = reason

    # New skips discovered in Phase 5
    for t in build_tests:
        if t.name in phase5_skip_reasons:
            continue
        if t.name in bl_diff:
            phase5_skip_reasons[t.name] = "diff blacklist"
        elif not (fort_exe_dir / t.fort_target).is_file():
            phase5_skip_reasons[t.name] = "fort exe missing"
        elif not (cpp_exe_dir / t.cpp_target).is_file():
            phase5_skip_reasons[t.name] = "cpp exe missing"

    compare_tests = [t for t in build_tests if t.name not in phase5_skip_reasons]
    n_cmp = len(compare_tests)
    w5 = len(str(len(build_tests)))

    print(f"{bold('Phase 5:')} Run & compare ({n_cmp} tests)")
    log_write(f"\nPhase 5: Run & compare ({n_cmp} tests)")
    log_write("=" * 60)
    t_phase = time.time()

    # Report ALL skips at the top
    result_names = {r.name for r in results}
    for t in tests:
        reason = phase5_skip_reasons.get(t.name)
        if reason:
            print(f"  {yellow('SKIP')} {cyan(t.name)} ({reason})")
            log_write(f"  SKIP {t.name} ({reason})")
            if t.name not in result_names:
                results.append(TestResult(name=t.name, skip_reason=reason))
                result_names.add(t.name)

    # Run & compare for active tests
    for i, t in enumerate(compare_tests, 1):
        r = TestResult(name=t.name)
        fe = fort_exe_dir / t.fort_target
        ce = cpp_exe_dir  / t.cpp_target

        r.fort_ok, fo = run_exe(fe)
        r.cpp_ok,  co = run_exe(ce)
        r.match = compare(fo, co)

        if r.passed:
            print(f"    [{i:>{w5}}/{len(build_tests)}] {green('PASS')} {t.name}")
            log_write(f"  PASS {t.name}")
        elif r.match is False:
            print(f"    [{i:>{w5}}/{len(build_tests)}] {red('DIFF')} {t.name}")
            log_write(f"  DIFF {t.name}")
            if not r.fort_ok: log_write(f"    Fortran run error: {fo}")
            if not r.cpp_ok:  log_write(f"    C++ run error: {co}")

            fl = fo.strip().splitlines() if fo.strip() else ["(empty)"]
            cl = co.strip().splitlines() if co.strip() else ["(empty)"]
            max_lines = max(len(fl), len(cl))
            log_write("  --- side-by-side ---")
            log_write(f"  {'Fortran'.ljust(30)} │ {'C++'}")
            log_write(f"  {'-' * 65}")
            for li in range(max_lines):
                fli = fl[li].rstrip() if li < len(fl) else ""
                cli = cl[li].rstrip() if li < len(cl) else ""
                if fli == cli:
                    log_write(f"  {fli.ljust(30)} │ {cli}")
                else:
                    log_write(f"  ✗ {fli.ljust(28)} │ ✗ {cli}")
            log_write(f"  {'-' * 65}")
            log_write()
        else:
            # match is True but one or both executables failed to run
            r.error = f"fort={'OK' if r.fort_ok else fo[:80]}, cpp={'OK' if r.cpp_ok else co[:80]}"
            print(f"    [{i:>{w5}}/{len(build_tests)}] {yellow('FAIL')} {t.name} — runtime error")
            log_write(f"  FAIL {t.name} — {r.error}")

        results.append(r)

    # Phase 5 summary
    n_pass = sum(1 for r in results if r.passed)
    n_diff = sum(1 for r in results if r.match is False)
    n_fail = sum(1 for r in results if r.error and not r.skipped and not r.passed and r.match is not False)
    n_skip_ph5 = len(tests) - n_pass - n_diff - n_fail
    parts = [f"{green(str(n_pass))} pass"]
    if n_diff: parts.append(f"{red(str(n_diff))} diff")
    if n_fail: parts.append(f"{yellow(str(n_fail))} fail")
    if n_skip_ph5: parts.append(f"{yellow(str(n_skip_ph5))} skipped")
    print(f"  {', '.join(parts)}  (total: {len(tests)})")

    # Record Phase 5 stats (skip = only tests skipped within Phase 5 itself)
    n_phase5_skip = len(build_tests) - n_cmp
    phase_stats["5_compare"] = {
        "total": len(build_tests),
        "ok": n_pass, "diff": n_diff, "fail": n_fail, "skip": n_phase5_skip,
        "time": time.time() - t_phase}

    log_fh.close()
    return results, phase_stats


def print_summary(results: list[TestResult], elapsed: float, phase_stats: dict | None = None):
    log_path = BUILD_DIR / "test_run.log"

    # ── Phase statistics table ─────────────────────────────────
    phase_labels = {
        "1_configure":  "1 Configure",
        "2_fortran":    "2 Fortran Build",
        "3_convert":    "3 Convert",
        "4_cpp":        "4 C++ Build",
        "5_compare":    "5 Compare",
    }
    phase_order = ["1_configure", "2_fortran", "3_convert", "4_cpp", "5_compare"]

    sep      = "─" * 79
    sep_hr   = f"  {'─'*18} {'─'*7} {'─'*7} {'─'*7} {'─'*7} {'─'*7} {'─'*8}"
    header   = f"  {'Phase':<18} {'Total':>7} {'PASS':>7} {'DIFF':>7} {'FAIL':>7} {'SKIP':>7} {'Time':>8}"

    # ── Terminal output (colored) ──────────────────────────────
    print(f"\n  {bold(sep)}")
    print(f"  {bold('Test Results Summary'.center(77))}")
    print(f"  {bold(sep)}")
    print(header)
    print(sep_hr)

    tot_total = tot_ok = tot_diff = tot_fail = tot_skip = 0
    for key in phase_order:
        s = phase_stats.get(key) if phase_stats else None
        if s is None:
            continue
        label = phase_labels.get(key, key)
        total  = s["total"]
        ok_col = s.get("ok", 0)
        diff_col = s.get("diff", 0)
        fail_col = s.get("fail", 0)
        skip_col = s.get("skip", 0)
        t = s.get("time", 0)
        tot_total += total
        tot_ok   += ok_col
        tot_diff += diff_col
        tot_fail += fail_col
        tot_skip += skip_col
        t_str = f"{t:>6.1f}s" if t else "      "

        print(f"  {label:<18} "
              f"{total:>7} "
              f"{green(f'{ok_col:>7}')} "
              f"{red(f'{diff_col:>7}')} "
              f"{yellow(f'{fail_col:>7}')} "
              f"{yellow(f'{skip_col:>7}')} "
              f"{t_str:>8}")

    t_str_total = f"{elapsed:>6.1f}s"
    print(sep_hr)
    print(f"  {'Overall':<18} "
          f"{tot_total:>7} "
          f"{green(f'{tot_ok:>7}')} "
          f"{red(f'{tot_diff:>7}')} "
          f"{yellow(f'{tot_fail:>7}')} "
          f"{yellow(f'{tot_skip:>7}')} "
          f"{t_str_total:>8}")
    print(f"  {bold(sep)}")
    print(f"\n  Detailed log: {log_path}")

    # ── Write plain version to log file ────────────────────────
    try:
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write("\n")
            lf.write("=" * 80 + "\n")
            lf.write("  Test Results Summary\n")
            lf.write("=" * 80 + "\n")
            lf.write(header + "\n")
            lf.write(sep_hr + "\n")

            tot_total = tot_ok = tot_diff = tot_fail = tot_skip = 0
            for key in phase_order:
                s = phase_stats.get(key) if phase_stats else None
                if s is None:
                    continue
                label = phase_labels.get(key, key)
                total  = s["total"]
                ok_col = s.get("ok", 0)
                diff_col = s.get("diff", 0)
                fail_col = s.get("fail", 0)
                skip_col = s.get("skip", 0)
                t = s.get("time", 0)
                tot_total += total
                tot_ok   += ok_col
                tot_diff += diff_col
                tot_fail += fail_col
                tot_skip += skip_col
                t_str = f"{t:>6.1f}s" if t else "      "

                lf.write(f"  {label:<18} {total:>7} {ok_col:>7} {diff_col:>7} "
                         f"{fail_col:>7} {skip_col:>7} {t_str:>8}\n")

            t_str_total = f"{elapsed:>6.1f}s"
            lf.write(sep_hr + "\n")
            lf.write(f"  {'Overall':<18} {tot_total:>7} {tot_ok:>7} {tot_diff:>7} "
                     f"{tot_fail:>7} {tot_skip:>7} {t_str_total:>8}\n")
            lf.write("=" * 80 + "\n")
    except OSError:
        pass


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
    p.add_argument("--phases", default="1,2,3,4,5",
                   help="Comma-separated phase numbers to run (1=configure,2=fort_build,"
                        "3=convert,4=cpp_build,5=compare, default: all)")
    args = p.parse_args()

    if args.clean and BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)

    # Parse phases
    try:
        phase_set = {int(s.strip()) for s in args.phases.split(",")}
        invalid = phase_set - {1, 2, 3, 4, 5}
        if invalid:
            print(f"{red('ERROR')}: invalid phase(s): {sorted(invalid)} (must be 1-5)")
            sys.exit(1)
    except ValueError:
        print(f"{red('ERROR')}: --phases must be comma-separated numbers, got: {args.phases}")
        sys.exit(1)

    tests = resolve_tests(args.names)
    if args.filter:
        tests = [t for t in tests if args.filter.lower() in t.name.lower()]

    if not tests:
        print("No tests found.")
        return

    single = sum(1 for t in tests if not t.is_multi_file)
    multi  = sum(1 for t in tests if t.is_multi_file)
    print(f"{bold('DeepF2C Test Runner')}")
    print(f"Tests: {len(tests)} ({single} single-file, {multi} multi-file)")
    print(f"Pipeline: run_pipeline.py  |  Compilers: gfortran + g++")
    print(f"Phases: {','.join(str(p) for p in sorted(phase_set))}")

    t0 = time.time()
    results, phase_stats = run_tests(tests, parallel=args.jobs,
                                     int8=args.int8, real8=args.real8,
                                     gfortran=args.gfortran, run_mode=args.run,
                                     phases=phase_set)
    elapsed = time.time() - t0
    print_summary(results, elapsed, phase_stats)

    if not args.keep and BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)

    if any(not r.passed for r in results):
        sys.exit(1)


if __name__ == "__main__":
    main()
