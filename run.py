#!/usr/bin/env python3
"""
DeepF2C Test Runner — thin CMake wrapper

Modes (--run):
  fort   Build Fortran executables
  f2c    Run pipeline (Fortran -> C++ conversion)
  cpp    Build C++ executables (implies convert)
  diff   Build Fortran + C++ + compare (via ctest)

Usage:
  python run.py                           # diff mode, all tests
  python run.py <test> ...                # specific tests
  python run.py --run f2c add_reals       # convert only
  python run.py --fc ifort                # use ifort
  python run.py -j4                       # parallel build
  python run.py --filter common           # filter by name
  python run.py --clean                   # wipe build dir
  python run.py --int8 --real8            # 8-byte flags
"""

import sys, subprocess, argparse, time, os, json
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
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
def ts() -> str:
    return datetime.now().strftime("%H:%M:%S")

def compiler_short(path: str) -> str:
    return Path(path).stem

def discover_tests() -> list[str]:
    tests: set[str] = set()
    for entry in sorted(TEST_DIR.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_dir():
            if (entry / "CMakeLists.txt").exists():
                tests.add(entry.name)
        elif entry.suffix.lower() in FORTRAN_EXTS:
            tests.add(entry.stem)
    return sorted(tests)

def load_blacklist() -> dict[str, set[str]]:
    if not BLACKLIST_PATH.exists():
        return {}
    with BLACKLIST_PATH.open() as f:
        return {k: set(v) for k, v in json.load(f).items()}

def intel_env() -> dict:
    env = {**os.environ}
    ivar = "/opt/intel/oneapi/setvars.sh"
    if os.path.isfile(ivar):
        out = subprocess.run(f"bash -c 'source {ivar} 2>/dev/null && env'",
            shell=True, capture_output=True, text=True)
        for line in out.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                env[k] = v
    return env

def cmake(cmd: list[str], env: dict, log_cb=None) -> tuple[int, list[str]]:
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, bufsize=1, env=env)
    lines = []
    for line in p.stdout:
        line = line.rstrip()
        lines.append(line)
        if log_cb:
            log_cb(line)
    p.wait()
    return p.returncode, lines

def cmake_verbose(target: str, env: dict, jobs: int = 1) -> tuple[int, list[str]]:
    env_v = {**env, "VERBOSE": "1"}
    cmd = ["cmake", "--build", str(BUILD_DIR), "--target", target]
    if jobs > 1:
        cmd.extend(["-j", str(jobs)])
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, bufsize=1, env=env_v)
    lines = [l.rstrip() for l in p.stdout]
    p.wait()
    return p.returncode, lines

def _target_label(t: str, fc_short: str) -> tuple[str, str]:
    """Extract (label_prefix, test_name) from a CMake target name."""
    if t.endswith("_cpp"):
        return "C++", t.removeprefix("f2c_").removesuffix("_cpp")
    elif t.endswith("_convert"):
        return "f2c", t.removeprefix("f2c_").removesuffix("_convert")
    else:
        return "Fortran", t.removeprefix("f2c_").removesuffix(f"_{fc_short}")

def _save_build_log(name: str, lp: str, lines: list[str]):
    """Append build output to gen/<name>/build.log."""
    gen_dir = os.path.join("build_test", "gen", name)
    os.makedirs(gen_dir, exist_ok=True)
    out_path = os.path.join(gen_dir, "build.log")
    with open(out_path, "a") as f:
        f.write(f"--- {lp} build ---\n")
        for l in lines:
            f.write(l + "\n")

def main():
    p = argparse.ArgumentParser(description="DeepF2C Test Runner")
    p.add_argument("names", nargs="*", help="Test names (default: all)")
    p.add_argument("-j", "--jobs", type=int, default=1, help="Parallel jobs")
    p.add_argument("--filter", default="", help="Filter by name substring")
    p.add_argument("--clean", action="store_true", help="Wipe build dir")
    p.add_argument("--int8", action="store_true", help="INTEGER is 8 bytes")
    p.add_argument("--real8", action="store_true", help="REAL is 8 bytes")
    p.add_argument("--fc", "--fortran-compiler", dest="fc", default="ifort")
    p.add_argument("--cc", "--cpp-compiler", dest="cc", default="g++")
    p.add_argument("--mode", "-m", choices=["debug", "release", "d", "r"],
                   default="debug", help="Build type: debug/release (default: debug)")
    p.add_argument("--run", choices=["fort", "f2c", "cpp", "diff"], default="diff")
    p.add_argument("-k", "--keep-going", action="store_true",
                   help="Continue building remaining targets after a failure")
    args = p.parse_args()

    fc_short = compiler_short(args.fc)
    blacklist = load_blacklist()
    bl = blacklist.get(fc_short, set())

    all_tests = discover_tests()
    if args.names:
        selected = [t for t in all_tests if t in args.names]
        missing = set(args.names) - set(selected)
        if missing:
            print(f"{ts()} {red('ERROR')}: test(s) not found: {', '.join(missing)}")
            sys.exit(1)
    else:
        selected = all_tests

    if args.filter:
        selected = [t for t in selected if args.filter.lower() in t.lower()]

    active   = [t for t in selected if t not in bl]
    skipped  = [t for t in selected if t in bl]

    if args.clean and BUILD_DIR.exists():
        import shutil
        shutil.rmtree(BUILD_DIR)

    build_env = intel_env()

    print(f"{ts()} {bold('DeepF2C Test Runner')}")
    print(f"{ts()} Tests: {len(selected)}  |  FC: {args.fc}  CC: {args.cc}  Mode: {args.run}")

    # ── CMake configure ────────────────────────────────────────
    cache = BUILD_DIR / "CMakeCache.txt"
    if cache.exists():
        cached_fc = "gfortran"
        for line in cache.read_text().splitlines():
            if line.startswith("FC_COMPILER:"):
                cached_fc = line.split("=", 1)[-1].strip()
                break
        if cached_fc != fc_short:
            print(f"{ts()} {yellow('FC_COMPILER changed:')} {cached_fc} -> {fc_short}, wiping")
            import shutil
            shutil.rmtree(BUILD_DIR)

    # Map short mode names
    _bt = {"debug": "Debug", "release": "Release", "d": "Debug", "r": "Release"}[args.mode]

    cfg_cmd = [
        "cmake", "-S", str(TEST_DIR), "-B", str(BUILD_DIR),
        f"-DCMAKE_BUILD_TYPE={_bt}",
        "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
        f"-DFC_COMPILER={fc_short}",
        f"-DCMAKE_Fortran_COMPILER={args.fc}",
        f"-DCMAKE_CXX_COMPILER={args.cc}",
    ]
    if args.int8:  cfg_cmd.append("-DINT8=ON")
    if args.real8: cfg_cmd.append("-DREAL8=ON")

    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    # Separate log files for cmake phases
    cmake_cfg_log = (BUILD_DIR / "cmake_config.log").open("w", encoding="utf-8", buffering=1)
    cmake_build_log = (BUILD_DIR / "cmake_build.log").open("w", encoding="utf-8", buffering=1)

    def log_cfg(msg=""):
        cmake_cfg_log.write(msg + "\n")
        cmake_cfg_log.flush()

    def log_build(msg=""):
        cmake_build_log.write(msg + "\n")
        cmake_build_log.flush()

    # test_run.log: summary/progress only (no raw cmake output)
    log_fh = (BUILD_DIR / "test_run.log").open("w", encoding="utf-8", buffering=1)

    def log(msg=""):
        log_fh.write(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}\n")
        log_fh.flush()

    t0 = time.time()
    code, lines = cmake(cfg_cmd, build_env, log_cb=log_cfg)
    cfg_time = time.time() - t0
    if code != 0:
        print(f"{ts()} {red('CONFIGURE FAILED')}")
        log("CONFIGURE FAILED")
        for l in lines[-20:]:
            print(f"  {l}"); log(l)
        log_fh.close(); sys.exit(1)
    print(f"{ts()} {green('OK')} Configure ({cfg_time:.1f}s)")
    log("Configure OK")
    # Clean any stale build.log files from previous runs
    import glob
    for f in glob.glob(str(BUILD_DIR / "gen" / "*" / "build.log")):
        os.remove(f)

    # ── Determine targets ──────────────────────────────────────
    if args.run == "fort":
        targets = [f"f2c_{t}_{fc_short}" for t in active]
        todo = active
    elif args.run == "f2c":
        bl_c = blacklist.get("convert", set()) | bl
        todo = [t for t in active if t not in bl_c]
        targets = [f"f2c_{t}_convert" for t in todo]
    elif args.run == "cpp":
        bl_c = set.union(*(blacklist.get(k, set()) for k in ("convert", "build"))) | bl
        todo = [t for t in active if t not in bl_c]
        targets = [f"f2c_{t}_cpp" for t in todo]
    else:  # diff
        bl_c = set.union(*(blacklist.get(k, set()) for k in ("convert", "build", "diff"))) | bl
        todo = [t for t in active if t not in bl_c]

        # Check for cached Fortran output .txt — skip Fortran build if exists
        cached_tests = set()
        build_fort = []
        for t in todo:
            txt = TEST_DIR / f"{t}_{fc_short}.txt"
            if txt.is_file():
                cached_tests.add(t)
            else:
                build_fort.append(t)

        targets = (
            [f"f2c_{t}_{fc_short}" for t in build_fort] +
            [f"f2c_{t}_cpp" for t in todo]
        )
        log(f"fort cached={cached_tests}  need_build={set(todo) - cached_tests}")

    # ── Compute blacklisted targets ────────────────────────────
    other_skip = (set(active) - set(todo)) if args.run != "fort" else set()

    # ── Report skipped (with sequence numbers) ─────────────────
    all_skipped = list(skipped) + list(other_skip)
    n_skip = len(all_skipped)
    w_skip = len(str(n_skip)) if n_skip else 1
    for i, t in enumerate(all_skipped, 1):
        print(f"{ts()} [{i:>{w_skip}}/{n_skip}] {yellow('SKIP')} {t}", flush=True)
        log(f"SKIP {t}")

    if not targets:
        print(f"{ts()} {yellow('No targets to build')}")
        log_fh.close(); return

    # ── Build targets (single batch, real-time monitoring) ──
    ok_list = []
    fail_list = []

    batch_cmd = ["cmake", "--build", str(BUILD_DIR)]
    if args.jobs > 1:
        batch_cmd.extend(["-j", str(args.jobs)])
    for t in targets:
        batch_cmd.extend(["--target", t])
    if args.keep_going:
        batch_cmd.extend(["--", "-k"])

    env_v = {**build_env, "VERBOSE": "1"}
    p = subprocess.Popen(batch_cmd, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, bufsize=1, env=env_v)
    built_targets = set()
    n_total = len(targets)
    w = len(str(n_total))
    for line in p.stdout:
        line = line.rstrip()
        log_build(line)
        if "Built target " in line:
            tname = line.split("Built target ", 1)[1].strip()
            if tname in targets:
                built_targets.add(tname)
                lp, name = _target_label(tname, fc_short)
                print(f"{ts()} [{len(built_targets):>{w}}/{n_total}] {green(f'OK {lp}')} {name}", flush=True)
                log(f"OK {lp} {name}")
    p.wait()
    code = p.returncode

    # Save build output to each target's gen dir (read from cmake_build.log)
    try:
        with open(BUILD_DIR / "cmake_build.log") as _lf:
            all_build_lines = _lf.read().splitlines()
    except (FileNotFoundError, OSError):
        all_build_lines = []
    for t in targets:
        lp, name = _target_label(t, fc_short)
        _save_build_log(name, lp, all_build_lines)

    n_seq = len(built_targets)
    for t in targets:
        if t in built_targets:
            ok_list.append(t)
        else:
            n_seq += 1
            fail_list.append(t)
            lp, name = _target_label(t, fc_short)
            print(f"{ts()} [{n_seq:>{w}}/{n_total}] {red(f'FAIL {lp}')} {name}", flush=True)
            log(f"FAIL {lp} {name}")
            if not args.keep_going:
                break

    if code != 0 and not args.keep_going:
        # fail-fast: stop building, show summary without extra message
        pass

    # Determine which tests built successfully
    if args.run == "diff":
        fort_ok = {t.removeprefix("f2c_").removesuffix(f"_{fc_short}") for t in ok_list
                   if t.endswith(f"_{fc_short}")}
        # Tests with cached .txt count as having Fortran built
        fort_ok |= cached_tests
        cpp_ok  = {t.removeprefix("f2c_").removesuffix("_cpp") for t in ok_list
                   if t.endswith("_cpp")}
        test_names = sorted(fort_ok & cpp_ok)
    else:
        test_names = [t for t in todo if f"f2c_{t}_{fc_short}" in ok_list
                      or f"f2c_{t}_cpp" in ok_list
                      or f"f2c_{t}_convert" in ok_list]
    build_time = time.time() - t0 - cfg_time

    # ── Run executables and save / compare output ──────────────
    passed = []
    failed_ctest = []
    
    if args.run == "fort":
        # Build succeeded: run Fortran executables and save output
        saved = 0
        for t in todo:
            exe = BUILD_DIR / "gen" / t / f"f2c_{t}_{fc_short}"
            if exe.is_file():
                try:
                    r = subprocess.run([str(exe)], capture_output=True, text=True,
                                      timeout=60, stdin=subprocess.DEVNULL)
                    (TEST_DIR / f"{t}_{fc_short}.txt").write_text(r.stdout)
                    saved += 1
                    print(f"  {green(f'Saved {t}_{fc_short}.txt')}")
                    log(f"Saved {t}_{fc_short}.txt")
                except Exception as e:
                    print(f"  {red(f'FAIL {t}: {e}')}")
                    log(f"FAIL run {t}: {e}")
        if saved:
            print(f"  {green(f'{saved} output files saved')}")

    if args.run == "diff" and test_names:
        print()
        print(f"{ts()} {bold('Running ctest...')}")
        ctest_cmd = ["ctest", "--test-dir", str(BUILD_DIR)]
        if args.jobs > 1:
            ctest_cmd.extend(["-j", str(args.jobs)])
        pattern = "|".join(f"^{tn}$" for tn in test_names)
        ctest_cmd.extend(["-R", pattern])
        log(f"CTest: {' '.join(ctest_cmd)}")
        code, ctest_out = cmake(ctest_cmd, build_env)
        log(f"CTest exit: {code}")
        # Write full ctest output to separate file
        ctest_log = BUILD_DIR / "ctest_output.log"
        with open(ctest_log, "w") as cf:
            cf.write(f"Command: {' '.join(ctest_cmd)}\n")
            cf.write(f"Exit: {code}\n\n")
            for l in ctest_out:
                cf.write(l + "\n")
        for l in ctest_out:
            log(f"  {l}")

        passed = [l for l in ctest_out if " Passed " in l]
        failed_ctest = [l for l in ctest_out if "***Failed" in l]
        for l in passed:
            import re as _re
            m = _re.search(r'Test\s+#\d+:\s+(\S+)', l)
            name = m.group(1) if m else ""
            print(f"{ts()} {green('PASS')} {name}")
        for l in failed_ctest:
            import re as _re
            m = _re.search(r'Test\s+#\d+:\s+(\S+)', l)
            name = m.group(1) if m else ""
            print(f"{ts()} {red('DIFF')} {name}")
        if not failed_ctest:
            print(f"{ts()} {green('All ctest passed')}")

    # ── Summary ────────────────────────────────────────────────
    sep_s = "-" * 55
    total_skip = len(skipped) + len(other_skip)
    
    # Compute unique test-level counts
    failed_test_names = set()
    for t in fail_list:
        _, n = _target_label(t, fc_short)
        failed_test_names.add(n)

    if args.run == "diff":
        n_pass = len(passed)
        n_diff = len(failed_ctest)
        n_fail_build = len(failed_test_names)
        n_skip = total_skip
        n_total_sum = n_pass + n_diff + n_fail_build + n_skip
        
        print(f"\n{ts()} {bold(sep_s)}")
        print(f"{ts()} {bold('Results'.center(52))}")
        print(f"{ts()} {bold(sep_s)}")
        hdr = f"{'':<8} {'Total':>8} {'PASS':>8} {'DIFF':>8} {'FAIL':>8} {'Skip':>8}"
        print(f"{ts()} {hdr}")
        print(f"{ts()} {'-'*8} {'-'*8} {'-'*8} {'-'*8} {'-'*8} {'-'*8}")
        print(f"{ts()} {'Test':<8} {n_total_sum:>8} {green(f'{n_pass:>8}')} "
              f"{red(f'{n_diff:>8}') if n_diff else f'{n_diff:>8}'} "
              f"{red(f'{n_fail_build:>8}') if n_fail_build else f'{n_fail_build:>8}'} "
              f"{yellow(f'{n_skip:>8}')}")
        print(f"{ts()} {bold(sep_s)}")
    else:
        print(f"\n{ts()} {bold(sep_s)}")
        print(f"{ts()} {bold('Results'.center(43))}")
        print(f"{ts()} {bold(sep_s)}")
        print(f"{ts()} {'':<5} {'Total':>8} {'OK':>8} {'FAIL':>8} {'Skip':>8}")
        print(f"{ts()} {'-'*5} {'-'*8} {'-'*8} {'-'*8} {'-'*8}")
        print(f"{ts()} {'Build':<5} {len(targets):>8} {len(ok_list):>8} "
              f"{len(fail_list):>8} {total_skip:>8}")
        print(f"{ts()} {bold(sep_s)}")
    
    print(f"\n  Log: {BUILD_DIR / 'test_run.log'}")

    has_diff = bool(failed_ctest)
    log(f"\nResults: {len(ok_list)} OK, {len(fail_list)} FAIL, "
        f"{len(failed_ctest)} DIFF, {total_skip} SKIP")
    log_fh.close()
    if fail_list or has_diff:
        sys.exit(1)
    sys.exit(0)

if __name__ == "__main__":
    main()
