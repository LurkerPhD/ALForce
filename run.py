#!/usr/bin/env python3
"""
DeepF2C Test Runner — Hybrid Python / CMake test framework.

Modes (--run):
  fort   Configure → build Fortran → run & save output to {FC}_{name}.txt
  f2c    Convert Fortran → C++ (depends on Fortran source files)
  cpp    Convert → build C++ → run C++ (depends on f2c)
  diff   Compare C++ output with saved Fortran .txt; auto-build Fortran if .txt missing

Usage:
  python run.py                           # diff mode, all tests
  python run.py <name> [<name> ...]       # diff mode, specific tests
  python run.py --run fort add_reals      # build & run Fortran, save output
  python run.py --run f2c add_reals       # convert only
  python run.py --run cpp  add_reals      # convert + build C++ + run C++
  python run.py --run diff add_reals      # compare C++ vs saved txt
  python run.py --fc ifort                # use ifort as Fortran compiler
  python run.py --cc clang++              # use clang++ as C++ compiler
  python run.py -j4                       # parallel build (4 jobs)
  python run.py --filter common           # filter tests by name
  python run.py --clean                   # wipe build dir before running
  python run.py --int8 --real8            # 8-byte integer/real flags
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
FORT_OUTPUT_DIR = TEST_DIR

FORTRAN_EXTS = {".f", ".for", ".f77", ".f90", ".f95", ".f03", ".f08",
                ".F", ".FOR", ".F77", ".F90", ".F95", ".F03", ".F08"}

G = "\033[32m"; R = "\033[31m"; Y = "\033[33m"; C = "\033[36m"; B = "\033[1m"; Z = "\033[0m"
def green(s):  return f"{G}{s}{Z}"
def red(s):    return f"{R}{s}{Z}"
def yellow(s): return f"{Y}{s}{Z}"
def cyan(s):   return f"{C}{s}{Z}"
def bold(s):   return f"{B}{s}{Z}"

def _compiler_short_name(path: str) -> str:
    return Path(path).stem

def _deploy_artifacts(output_dir: Path, fort_sources: list[Path]):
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

def load_blacklist() -> dict[str, set[str]]:
    if not BLACKLIST_PATH.exists():
        return {}
    with BLACKLIST_PATH.open() as f:
        raw = json.load(f)
    return {k: set(v) for k, v in raw.items()}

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

def _cmake(cmd: list[str], env: dict | None = None) -> tuple[bool, list[str]]:
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, bufsize=1, env=env)
    lines = []
    for line in p.stdout:
        line = line.rstrip()
        if line:
            lines.append(line)
    p.wait()
    return p.returncode == 0, lines

def _build_targets(targets: list[str], jobs: int,
                   fort_exe_dir: Path, cpp_exe_dir: Path,
                   log, *, start: int = 1,
                   cmake_env: dict | None = None) -> dict[str, bool]:
    n = len(targets)
    w = len(str(n))
    result: dict[str, bool] = {}
    for i, t in enumerate(targets, start=start):
        print(f"    [{i:>{w}}/{n}] {cyan(t)} ...", end=" ", flush=True)
        cmd = ["cmake", "--build", str(BUILD_DIR)]
        if jobs > 1:
            cmd.extend(["-j", str(jobs)])
        cmd.extend(["--target", t])
        ok, lines = _cmake(cmd, cmake_env)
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

def run_exe(path: Path, timeout: int = 60, env: dict = None) -> tuple[bool, str]:
    try:
        p = subprocess.run([str(path)], cwd=BUILD_DIR.as_posix(),
                          capture_output=True, text=True, timeout=timeout,
                          stdin=subprocess.DEVNULL, env=env)
        return True, p.stdout
    except subprocess.TimeoutExpired:
        return False, "TIMEOUT"
    except Exception as e:
        return False, str(e)

def _normalize_number(s: str) -> str:
    try:
        val = float(s.replace('D', 'E').replace('d', 'e'))
        return f"{val:.15g}"
    except ValueError:
        return s

def _normalize_line(line: str) -> str:
    import re
    line = line.rstrip()
    tokens = line.split()
    normalized = []
    for tok in tokens:
        # Complex number token:  (real,imag)   e.g., (0.83373,0.988898)
        cm = re.match(r'^\(([^,]+),([^)]+)\)$', tok)
        if cm:
            r_str, i_str = cm.group(1), cm.group(2)
            try:
                r_val = float(r_str.replace('D', 'E').replace('d', 'e'))
                i_val = float(i_str.replace('D', 'E').replace('d', 'e'))
                normalized.append(f"({r_val:.15g},{i_val:.15g})")
                continue
            except ValueError:
                pass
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

def fort_output_path(fc_short: str, test_name: str) -> Path:
    return FORT_OUTPUT_DIR / f"{test_name}_{fc_short}.txt"

def read_fort_output(fc_short: str, test_name: str) -> str | None:
    p = fort_output_path(fc_short, test_name)
    if p.is_file():
        return p.read_text(encoding="utf-8")
    return None

def write_fort_output(fc_short: str, test_name: str, output: str):
    p = fort_output_path(fc_short, test_name)
    p.write_text(output, encoding="utf-8")

def run_tests(tests: list[TestCase],
              fc_path: str = "gfortran", cc_path: str = "g++",
              parallel: int = 1, filter_pat: str = "",
              int8: bool = False, real8: bool = False,
              run_mode: str = "diff",
              compare_mode: str = "txt") -> tuple[list[TestResult], dict]:
    if filter_pat:
        tests = [t for t in tests if filter_pat.lower() in t.name.lower()]

    fc_short = _compiler_short_name(fc_path)
    phase_stats: dict[str, dict] = {}
    blacklist = load_blacklist()
    bl_compiler = blacklist.get(fc_short, set())
    bl_convert  = set(blacklist.get("convert", set())) | bl_compiler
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

    skip_reasons: dict[str, str] = {}
    _phase_num = 0
    def _next_phase() -> str:
        nonlocal _phase_num
        _phase_num += 1
        return f"Phase {_phase_num}:"

    print(f"{bold('DeepF2C Test Runner')}")
    print(f"Tests: {len(tests)}")
    print(f"Pipeline: run_pipeline.py  |  FC: {fc_path}  |  CC: {cc_path}")
    print(f"Mode: {run_mode}")

    def _cmake_compiler_args() -> list[str]:
        return [f"-DCMAKE_Fortran_COMPILER={fc_path}",
                f"-DCMAKE_CXX_COMPILER={cc_path}"]

    def _do_configure() -> bool:
        nonlocal phase_stats
        ph = _next_phase()
        print(f"\n{bold(ph)} CMake configure ...")
        log_write(f"{ph} CMake configure")
        log_write("=" * 60)

        # Auto-clean CMake cache if compiler changed
        _cache_path = Path(BUILD_DIR) / "CMakeCache.txt"
        if _cache_path.is_file():
            _cached_fc = "gfortran"
            for _line in _cache_path.read_text().splitlines():
                if _line.startswith("FC_COMPILER:"):
                    _cached_fc = _line.split("=", 1)[-1].strip()
                    break
            if _cached_fc != fc_short:
                print(f"  {yellow('FC_COMPILER changed:')} {_cached_fc} → {fc_short}, wiping cache")
                import shutil
                shutil.rmtree(BUILD_DIR)
                BUILD_DIR.mkdir(parents=True, exist_ok=True)

        cfg_cmd = ["cmake", "-S", str(TEST_DIR), "-B", str(BUILD_DIR),
                    "-DCMAKE_BUILD_TYPE=Debug"]
        cfg_cmd.extend(_cmake_compiler_args())
        cfg_cmd.append(f"-DFC_COMPILER={fc_short}")
        if int8:     cfg_cmd.append("-DINT8=ON")
        if real8:    cfg_cmd.append("-DREAL8=ON")
        t_phase = time.time()
        cfg_ok, cfg_lines = _cmake(cfg_cmd, _build_env)
        if not cfg_ok:
            print(f"  {red('CONFIGURE FAILED')} — see {log_path}")
            log_write("  CONFIGURE FAILED")
            for line in cfg_lines:
                log_write(f"    {line}")
            log_fh.close()
            return False
        phase_stats["1_configure"] = {
            "total": len(tests), "ok": len(tests), "fail": 0, "skip": 0, "diff": 0,
            "time": time.time() - t_phase}
        print(f"  {green('✓')} Configure done")
        return True

    def _intel_env() -> dict:
        """Return environment with Intel oneAPI vars if using ifort."""
        env = {**os.environ}
        if fc_short == "ifort" or "intel" in fc_path.lower():
            _vars = "/opt/intel/oneapi/setvars.sh"
            if os.path.isfile(_vars):
                import subprocess as _sp
                _out = _sp.run(f"bash -c 'source {_vars} 2>/dev/null && env'",
                               shell=True, capture_output=True, text=True)
                for _line in _out.stdout.splitlines():
                    if "=" in _line:
                        _k, _v = _line.split("=", 1)
                        env[_k] = _v
        return env

    _build_env = _intel_env()

    def _build_fortran(build_tests: list[TestCase]) -> set[str]:
        nonlocal phase_stats
        n_build = len(build_tests)
        if n_build == 0:
            return set()
        ph = _next_phase()
        print(f"\n{bold(ph)} Build Fortran executables ({n_build} tests)")
        log_write(f"\n{ph} Fortran build ({n_build} tests)")
        log_write("=" * 60)
        t_phase = time.time()
        ft = [f"f2c_{t.name}_{fc_short}" for t in build_tests]
        ft_ok = _build_targets(ft, parallel, fort_exe_dir, cpp_exe_dir, log_write, cmake_env=_build_env)
        fortran_ok = {t.removeprefix("f2c_").removesuffix(f"_{fc_short}") for t, ok in ft_ok.items() if ok}
        n_fok = len(fortran_ok)
        n_ffail = n_build - n_fok
        phase_stats["2_fortran"] = {
            "total": n_build, "ok": n_fok, "fail": n_ffail, "skip": 0,
            "time": time.time() - t_phase}
        parts = [f"{green(str(n_fok))} built"]
        if n_ffail: parts.append(f"{red(str(n_ffail))} failed")
        print(f"  {', '.join(parts)}  (total: {n_build})")
        return fortran_ok

    def _do_convert(convert_tests: list[TestCase]) -> set[str]:
        nonlocal phase_stats
        if not convert_tests:
            return set()
        n_conv = len(convert_tests)
        wc = len(str(n_conv))
        ph = _next_phase()
        print(f"\n{bold(ph)} Convert Fortran → C++ ({n_conv} tests)")
        log_write(f"\n{ph} Convert ({n_conv} tests)")
        log_write("=" * 60)
        converted_ok: set[str] = set()
        _pipe_env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        from concurrent.futures import ThreadPoolExecutor, as_completed
        import threading

        def _build_cmd(tc: TestCase) -> list[str]:
            cmd = [sys.executable, str(PROJECT_ROOT / "run_pipeline.py")]
            # For multi-file tests, check for f2c_convert.txt to determine
            # which files to convert (the rest stay as native Fortran).
            sources = list(tc.fort_sources)
            if tc.is_multi_file and sources:
                parent_dir = sources[0].parent
                convert_list = parent_dir / "f2c_convert.txt"
                if convert_list.exists():
                    convert_names = set(
                        line.strip() for line in convert_list.read_text().splitlines()
                        if line.strip() and not line.strip().startswith('#'))
                    sources = [s for s in sources if s.name in convert_names]
                    if not sources:
                        print(f"    {yellow('WARN')}: f2c_convert.txt matched no files for {tc.name}")
            cmd.extend(str(s) for s in sources)
            cmd.extend(["--work-dir",   str(BUILD_DIR / "work" / tc.name)])
            cmd.extend(["--output-dir", str(BUILD_DIR / "gen" / tc.name)])
            cmd.append("--force")
            cmd.extend(["--fc", fc_short])
            if int8:     cmd.append("--int8")
            if real8:    cmd.append("--real8")
            # Pass Fortran include paths (same as CMakeLists.txt)
            cmd.extend(["--include-dir", str(TEST_DIR)])
            cmd.extend(["--include-dir", str(TEST_DIR / "include")])
            return cmd

        def _convert_one(tc: TestCase) -> tuple[str, bool, list[str]]:
            try:
                p = subprocess.run(_build_cmd(tc), capture_output=True, text=True,
                                   timeout=120, env=_pipe_env)
                lines = [l.rstrip() for l in p.stdout.splitlines() if l.strip()]
                return tc.name, p.returncode == 0, lines
            except subprocess.TimeoutExpired:
                return tc.name, False, ["TIMEOUT (120s)"]

        t_phase = time.time()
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
        phase_stats["3_convert"] = {
            "total": phase_stats.get("2_fortran", {}).get("ok", n_conv),
            "ok": n_cok, "fail": n_cfail, "skip": 0,
            "time": time.time() - t_phase}
        parts = [f"{green(str(n_cok))} converted"]
        if n_cfail: parts.append(f"{red(str(n_cfail))} failed")
        print(f"  {', '.join(parts)}  (total: {n_conv})")
        return converted_ok

    def _build_cpp(cpp_tests: list[TestCase]) -> set[str]:
        nonlocal phase_stats
        if not cpp_tests:
            return set()
        cpt_names = [f"f2c_{t.name}_cpp" for t in cpp_tests]
        ph = _next_phase()
        print(f"\n{bold(ph)} Build C++ executables ({len(cpt_names)} tests)")
        log_write(f"\n{ph} C++ build ({len(cpt_names)} tests)")
        log_write("=" * 60)
        t_phase = time.time()
        cpp_ok = _build_targets(cpt_names, parallel, fort_exe_dir, cpp_exe_dir, log_write, cmake_env=_build_env)
        cpp_ok_names = {t.removeprefix("f2c_").removesuffix("_cpp")
                        for t, ok in cpp_ok.items() if ok}
        n_cok = len(cpp_ok_names)
        n_cfail = len(cpt_names) - n_cok
        phase_stats["4_cpp"] = {
            "total": phase_stats.get("3_convert", {}).get("ok", len(cpt_names)),
            "ok": n_cok, "fail": n_cfail, "skip": 0,
            "time": time.time() - t_phase}
        parts = [f"{green(str(n_cok))} built"]
        if n_cfail: parts.append(f"{red(str(n_cfail))} failed")
        print(f"  {', '.join(parts)}  (total: {len(cpt_names)})")
        return cpp_ok_names

    # ════════════════════════════════════════════════════════════
    # Mode dispatch
    # ════════════════════════════════════════════════════════════

    if run_mode == "fort":
        if not _do_configure():
            log_fh.close()
            return results, phase_stats
        active = [t for t in tests if t.name not in bl_compiler]
        fortran_ok = _build_fortran(active)
        ph = _next_phase()
        print(f"\n{bold(ph)} Run Fortran & save output ({len(active)} tests)")
        log_write(f"\n{ph} Run Fortran & save")
        log_write("=" * 60)
        t_phase = time.time()
        n_run_ok = 0
        n_run_fail = 0
        for t in active:
            exe = fort_exe_dir / f"f2c_{t.name}_{fc_short}"
            if not exe.is_file():
                r = TestResult(name=t.name, skip_reason="fort exe missing")
                results.append(r)
                print(f"  {yellow('SKIP')} {cyan(t.name)} (exe missing)")
                log_write(f"  SKIP {t.name} (exe missing)")
                continue
            ok, out = run_exe(exe)
            if ok:
                write_fort_output(fc_short, t.name, out)
                n_run_ok += 1
                r = TestResult(name=t.name, fort_ok=True, cpp_ok=False, match=None)
                print(f"  {green('✓')} {t.name}  →  {fort_output_path(fc_short, t.name).name}")
                log_write(f"  OK {t.name}")
            else:
                n_run_fail += 1
                r = TestResult(name=t.name, fort_ok=False, error=out[:80])
                print(f"  {red('FAIL')} {t.name} — {out[:60]}")
                log_write(f"  FAIL {t.name} — {out[:60]}")
            results.append(r)
        phase_stats["5_run"] = {
            "total": len(active), "ok": n_run_ok, "fail": n_run_fail,
            "diff": 0, "skip": 0, "time": time.time() - t_phase}
        print(f"  {green(str(n_run_ok))} ok, {red(str(n_run_fail))} failed  (total: {len(active)})")

    elif run_mode == "f2c":
        active = [t for t in tests if t.name not in bl_compiler]
        converted_ok = _do_convert(active)
        for t in active:
            if t.name in converted_ok:
                results.append(TestResult(name=t.name, fort_ok=True, cpp_ok=False))
            else:
                results.append(TestResult(name=t.name, skip_reason="convert failed"))

    elif run_mode == "cpp":
        active = [t for t in tests if t.name not in bl_compiler]
        f2c_active = [t for t in active if t.name not in bl_convert]
        for t in active:
            if t.name in bl_convert:
                skip_reasons[t.name] = "convert blacklist"
        converted_ok = _do_convert(f2c_active)
        cpp_active = [t for t in f2c_active if t.name in converted_ok]
        for t in f2c_active:
            if t.name not in converted_ok:
                skip_reasons[t.name] = "convert failed"
        if cpp_active and not _do_configure():
            log_fh.close()
            return results, phase_stats
        cpp_ok_names = _build_cpp(cpp_active)
        ph = _next_phase()
        print(f"\n{bold(ph)} Run C++ ({len(cpp_active)} tests)")
        log_write(f"\n{ph} Run C++")
        log_write("=" * 60)
        t_phase = time.time()
        n_run_ok = 0
        n_run_fail = 0
        for t in cpp_active:
            exe = cpp_exe_dir / f"f2c_{t.name}_cpp"
            if not exe.is_file():
                r = TestResult(name=t.name, skip_reason="cpp exe missing")
                results.append(r)
                print(f"  {yellow('SKIP')} {cyan(t.name)} (exe missing)")
                continue
            ok, out = run_exe(exe)
            if ok:
                n_run_ok += 1
                r = TestResult(name=t.name, fort_ok=True, cpp_ok=True, match=None)
                results.append(r)
                print(f"  {green('✓')} {t.name}")
                print(out, end="")
                log_write(f"  OK {t.name}")
            else:
                n_run_fail += 1
                r = TestResult(name=t.name, fort_ok=True, cpp_ok=False, error=out[:80])
                results.append(r)
                print(f"  {red('FAIL')} {t.name} — {out[:60]}")
                log_write(f"  FAIL {t.name} — {out[:60]}")
        phase_stats["5_run"] = {
            "total": len(cpp_active), "ok": n_run_ok, "fail": n_run_fail,
            "diff": 0, "skip": 0, "time": time.time() - t_phase}
        print(f"  {green(str(n_run_ok))} ok, {red(str(n_run_fail))} failed  (total: {len(cpp_active)})")
        for t in tests:
            reason = skip_reasons.get(t.name)
            if reason and t.name not in {r.name for r in results}:
                results.append(TestResult(name=t.name, skip_reason=reason))
                print(f"  {yellow('SKIP')} {cyan(t.name)} ({reason})")

    elif run_mode == "diff":
        bl_skip = [t for t in tests if t.name in bl_compiler]
        active   = [t for t in tests if t.name not in bl_compiler]
        for t in bl_skip:
            results.append(TestResult(name=t.name, skip_reason=f"{fc_short} blacklist"))
            log_write(f"  SKIP {t.name} ({fc_short} blacklist)")
        if compare_mode == "live":
            need_fort = list(active)
            have_fort = []
        else:
            need_fort = [t for t in active if not read_fort_output(fc_short, t.name)]
            have_fort = [t for t in active if read_fort_output(fc_short, t.name)]
        fort_ok_set: set[str] = set()
        if need_fort:
            if not _do_configure():
                log_fh.close()
                return results, phase_stats
            fort_ok_set = _build_fortran(need_fort)
            for t in need_fort:
                exe = fort_exe_dir / f"f2c_{t.name}_{fc_short}"
                if exe.is_file() and t.name in fort_ok_set:
                    ok, out = run_exe(exe)
                    if ok:
                        write_fort_output(fc_short, t.name, out)
                        have_fort.append(t)
                        print(f"  {green('✓')} {t.name} output saved")
                    else:
                        skip_reasons[t.name] = "fort runtime error"
                        print(f"  {red('✗')} {t.name} runtime error: {out[:60]}")
                else:
                    skip_reasons[t.name] = "fort build failed"
                    print(f"  {red('✗')} {t.name} build failed")
        # Merge compiler blacklist and cached-txt hits into Fortran build stats
        _total_tests = len(tests)
        _bl_count = len(bl_skip)
        if need_fort and fort_ok_set:
            # Some were actually built
            _built = len(fort_ok_set)
            # In txt mode the rest have cached output
            _cached = len([t for t in active if t.name not in fort_ok_set and t.name not in skip_reasons and read_fort_output(fc_short, t.name)])
        else:
            _built = 0
            # All active tests have cached output (or errored out)
            _cached = len([t for t in active if t.name not in skip_reasons and read_fort_output(fc_short, t.name)])
        _fort_pass = _built + _cached
        _fort_fail = len(active) - _fort_pass
        phase_stats["2_fortran"] = {
            "total": _total_tests,
            "ok": _fort_pass,
            "fail": _fort_fail,
            "skip": _bl_count,
            "time": phase_stats.get("2_fortran", {}).get("time", 0)}
        f2c_active = [t for t in have_fort if t.name not in bl_convert and t.name not in skip_reasons]
        for t in have_fort:
            if t.name in bl_convert and t.name not in skip_reasons:
                skip_reasons[t.name] = "convert blacklist"
        converted_ok = _do_convert(f2c_active)
        for t in f2c_active:
            if t.name not in converted_ok:
                skip_reasons[t.name] = "convert failed"
        cpp_active = [t for t in f2c_active if t.name not in skip_reasons]
        if cpp_active:
            if not need_fort:
                if not _do_configure():
                    log_fh.close()
                    return results, phase_stats
            cpp_ok_names = _build_cpp(cpp_active)
            for t in cpp_active:
                if t.name in bl_build and t.name not in skip_reasons:
                    skip_reasons[t.name] = "build blacklist"
        else:
            cpp_ok_names = set()
        bl_diff_skip = 0
        for t in cpp_active:
            if t.name in bl_diff and t.name not in skip_reasons:
                skip_reasons[t.name] = "diff blacklist"
                bl_diff_skip += 1
        compare_active = [t for t in cpp_active if t.name in cpp_ok_names and t.name not in skip_reasons]
        n_cmp = len(compare_active)
        ph = _next_phase()
        print(f"\n{bold(ph)} Run & compare ({n_cmp} tests)")
        log_write(f"\n{ph} Run & compare ({n_cmp} tests)")
        log_write("=" * 60)
        t_phase = time.time()
        result_names = {r.name for r in results}
        for t in tests:
            reason = skip_reasons.get(t.name)
            if reason and t.name not in result_names:
                results.append(TestResult(name=t.name, skip_reason=reason))
                result_names.add(t.name)
                print(f"  {yellow('SKIP')} {cyan(t.name)} ({reason})")
                log_write(f"  SKIP {t.name} ({reason})")
        w5 = len(str(len(tests)))
        for i, t in enumerate(compare_active, 1):
            r = TestResult(name=t.name)
            fo = read_fort_output(fc_short, t.name)
            if fo is None:
                r.skip_reason = "fort output missing"
                results.append(r)
                print(f"    [{i:>{w5}}/{len(tests)}] {yellow('SKIP')} {t.name} (fort output missing)")
                continue
            ce = cpp_exe_dir / f"f2c_{t.name}_cpp"
            r.fort_ok = True
            r.cpp_ok, co = run_exe(ce, env=_build_env)
            r.match = compare(fo, co) if r.cpp_ok else False
            if r.passed:
                print(f"    [{i:>{w5}}/{len(tests)}] {green('PASS')} {t.name}")
                log_write(f"  PASS {t.name}")
            elif r.match is False:
                print(f"    [{i:>{w5}}/{len(tests)}] {red('DIFF')} {t.name}")
                log_write(f"  DIFF {t.name}")
                if not r.cpp_ok:
                    log_write(f"    C++ run error: {co}")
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
                r.error = f"cpp={'OK' if r.cpp_ok else co[:80]}"
                print(f"    [{i:>{w5}}/{len(tests)}] {yellow('FAIL')} {t.name} — runtime error")
                log_write(f"  FAIL {t.name} — {r.error}")
            results.append(r)
        n_pass = sum(1 for r in results if r.passed)
        n_diff = sum(1 for r in results if r.match is False)
        n_fail = sum(1 for r in results if r.error and not r.skipped and not r.passed and r.match is not False)
        _cpp_ok = phase_stats.get("4_cpp", {}).get("ok", len(tests))
        phase_stats["5_compare"] = {
            "total": _cpp_ok,
            "ok": n_pass, "diff": n_diff,
            "fail": n_fail,
            "skip": _cpp_ok - n_pass - n_diff - n_fail,
            "time": time.time() - t_phase}
    log_fh.close()
    return results, phase_stats


def print_summary(results: list[TestResult], elapsed: float,
                  phase_stats: dict | None = None,
                  run_mode: str = "diff"):
    log_path = BUILD_DIR / "test_run.log"
    phase_labels = {
        "2_fortran": "1 Fortran构建",
        "3_convert": "2 转换",
        "4_cpp": "3 C++构建",
        "5_compare": "4 运行对比",
        "5_run": "4 运行对比",
    }
    phase_order = ["2_fortran", "3_convert", "4_cpp", "5_compare", "5_run"]
    sep = "─" * 69
    sep_hr = f"  {'─'*16} {'─'*10} {'─'*10} {'─'*10} {'─'*10} {'─'*10}"
    header = f"  {'Phase':<16} {'TOTAL':>10} {'SKIP':>10} {'FAIL':>10} {'PASS':>10} {'Time':>10}"

    print(f"\n  {bold(sep)}")
    print(f"  {bold('Test Results Summary'.center(67))}")
    print(f"  {bold(sep)}")
    print(header)
    print(sep_hr)
    for key in phase_order:
        s = phase_stats.get(key) if phase_stats else None
        if s is None:
            continue
        label = phase_labels.get(key, key)
        total = s["total"]
        ok_col = s.get("ok", 0)
        skip_col = s.get("skip", 0)
        diff_col = s.get("diff", 0)
        fail_col = total - ok_col - skip_col
        # BL row: skip is the only failure
        if label.startswith("  "):
            skip_col = total - ok_col
            fail_col = total - ok_col - skip_col
        t = s.get("time", 0)
        t_str = f"{t:>6.1f}s" if t else "     -"
        print(f"  {label:<16} {total:>10} "
              f"{yellow(f'{skip_col:>10}')} "
              f"{red(f'{fail_col:>10}')} "
              f"{green(f'{ok_col:>10}')} {t_str:>10}")
    o_total = len(results)
    if run_mode == "diff":
        o_ok = sum(1 for r in results if r.passed)
        o_diff = sum(1 for r in results if r.match is False)
        # SKIP = sum of all phase-level skips (compiler bl + diff bl + etc.)
        o_skipped = sum(s.get("skip", 0) for s in phase_stats.values()) if phase_stats else 0
        o_fail = o_total - o_ok - o_skipped
        ok_label = "PASS"
    else:
        # fort / f2c / cpp modes — count 'ok' (no compare done)
        o_ok = sum(1 for r in results if r.fort_ok or r.cpp_ok)
        o_diff = 0
        o_skipped = sum(s.get("skip", 0) for s in phase_stats.values()) if phase_stats else 0
        o_fail = o_total - o_ok - o_skipped
        ok_label = "OK"
    t_str_total = f"{elapsed:>6.1f}s"
    print(sep_hr)
    print(f"  {'Overall':<16} {o_total:>10} "
          f"{yellow(f'{o_skipped:>10}')} "
          f"{red(f'{o_fail:>10}')} "
          f"{green(f'{o_ok:>10}')} {t_str_total:>10}")
    print(f"  {bold(sep)}")
    print(f"\n  Detailed log: {log_path}")
    try:
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write("\n")
            lf.write("=" * 70 + "\n")
            lf.write("  Test Results Summary\n")
            lf.write("=" * 70 + "\n")
            lf.write(header + "\n")
            lf.write(sep_hr + "\n")
            for key in phase_order:
                s = phase_stats.get(key) if phase_stats else None
                if s is None:
                    continue
                label = phase_labels.get(key, key)
                total = s["total"]
                ok_col = s.get("ok", 0)
                skip_col = s.get("skip", 0)
                diff_col = s.get("diff", 0)
                fail_col = total - ok_col - skip_col
                if label.startswith("  "):
                    skip_col = total - ok_col
                t = s.get("time", 0)
                t_str = f"{t:>6.1f}s" if t else "     -"
                lf.write(f"  {label:<16} {total:>10} {skip_col:>10} "
                         f"{fail_col:>10} {ok_col:>10} {t_str:>10}\n")
            lf.write(sep_hr + "\n")
            lf.write(f"  {'Overall':<16} {o_total:>10} {o_skipped:>10} "
                     f"{o_fail:>10} {o_ok:>10} {t_str_total:>10}\n")
            lf.write("=" * 70 + "\n")
    except OSError:
        pass


def main():
    p = argparse.ArgumentParser(description="DeepF2C Test Runner")
    p.add_argument("names", nargs="*", help="Test names to run (default: all)")
    p.add_argument("-j", "--jobs", type=int, default=1, help="Parallel build jobs")
    p.add_argument("--filter", default="", help="Filter tests by name substring")
    p.add_argument("--clean", action="store_true", help="Delete build dir before running")
    p.add_argument("--int8", action="store_true",
                   help="INTEGER is 8 bytes (-fdefault-integer-8)")
    p.add_argument("--real8", action="store_true",
                   help="REAL is 8 bytes (-fdefault-real-8)")

    p.add_argument("--fc", "--fortran-compiler", dest="fc", default="ifort",
                   help="Fortran compiler path/name (default: ifort)")
    p.add_argument("--cc", "--cpp-compiler", dest="cc", default="g++",
                   help="C++ compiler path/name (default: g++)")
    p.add_argument("--run", choices=["fort", "f2c", "cpp", "diff"], default="diff",
                   help="fort=build & run Fortran & save output; "
                        "f2c=convert only; "
                        "cpp=convert+build+run C++; "
                        "diff=compare C++ vs saved Fortran output (default)")
    p.add_argument("--compare-mode", choices=["txt", "live"], default="txt",
                   help="txt=compare C++ against cached .txt (default); "
                        "live=build & run Fortran fresh, compare live, update .txt")
    args = p.parse_args()

    if args.clean and BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)

    tests = resolve_tests(args.names)
    if args.filter:
        tests = [t for t in tests if args.filter.lower() in t.name.lower()]

    if not tests:
        print("No tests found.")
        return

    t0 = time.time()
    results, phase_stats = run_tests(tests,
                                     fc_path=args.fc, cc_path=args.cc,
                                     parallel=args.jobs,
                                     int8=args.int8, real8=args.real8,
                                     run_mode=args.run,
                                     compare_mode=args.compare_mode)
    elapsed = time.time() - t0
    print_summary(results, elapsed, phase_stats, args.run)

    if any(not r.passed for r in results):
        sys.exit(1)

if __name__ == "__main__":
    main()
