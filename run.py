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
  python run.py                           # default: clean build dir
  python run.py --no-clean               # skip cleaning build dir
  python run.py --int8                   # 8-byte integer & real flags
  python run.py --dry-run               # print target counts, skip build
"""

import sys, subprocess, argparse, time, os, json, re
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
TEST_DIR = PROJECT_ROOT / "tests"
BUILD_DIR = PROJECT_ROOT / "build_test"  # default, overridable via --build-dir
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

def _target_label(t: str, fc_short: str) -> tuple[str, str]:
    """Extract (label_prefix, test_name) from a CMake target name."""
    if t.endswith("_cpp"):
        return "C++", t.removeprefix("f2c_").removesuffix("_cpp")
    elif t.endswith("_convert"):
        return "f2c", t.removeprefix("f2c_").removesuffix("_convert")
    else:
        return "Fortran", t.removeprefix("f2c_").removesuffix(f"_{fc_short}")

def main():
    p = argparse.ArgumentParser(description="DeepF2C Test Runner")
    p.add_argument("names", nargs="*", help="Test names (default: all)")
    p.add_argument("-j", "--jobs", type=int, default=16, help="Parallel jobs (default: 20)")
    p.add_argument("--filter", default="", help="Filter by name substring")
    p.add_argument("--build-dir", "--bd", dest="build_dir", default=None,
                   help="Build directory (default: build_test)")
    p.add_argument("--no-clean", action="store_true", help="Skip cleaning build dir")
    p.add_argument("-i8", "--int8", action="store_true", help="INTEGER & REAL are 8 bytes")
    p.add_argument("--fc", "--fortran-compiler", dest="fc", default="ifort")
    p.add_argument("--cc", "--cpp-compiler", dest="cc", default="g++")
    p.add_argument("--mode", "-m", choices=["debug", "release", "d", "r"],
                   default="release", help="Build type: debug/release (default: release)")
    p.add_argument("--run", choices=["fort", "f2c", "cpp", "diff"], default="diff")
    p.add_argument("-k", "--keep-going", action="store_true",
                   help="Continue building remaining targets after a failure")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="Show full compiler commands in build output")
    p.add_argument("-rc", "--refresh-cache", action="store_true",
                   help="Delete cached Fortran .txt files before build")
    p.add_argument("--dry-run", action="store_true",
                   help="Print target counts and exit without building")
    args = p.parse_args()

    if args.build_dir:
        global BUILD_DIR
        BUILD_DIR = Path(args.build_dir)
        if not BUILD_DIR.is_absolute():
            BUILD_DIR = PROJECT_ROOT / BUILD_DIR

    fc_short = compiler_short(args.fc)
    int8_suffix = "_i8" if args.int8 else "_i4"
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

    if args.refresh_cache:
        removed = 0
        for t in active:
            txt = TEST_DIR / f"{t}_{fc_short}{int8_suffix}.txt"
            if txt.exists():
                txt.unlink()
                removed += 1
        if removed:
            print(f"{ts()} {yellow(f'Removed {removed} cached .txt file(s)')}")

    if not args.no_clean and BUILD_DIR.exists():
        import shutil
        shutil.rmtree(BUILD_DIR)

    build_env = intel_env()

    print(f"{ts()} {bold('DeepF2C Test Runner')}")
    print(f"{ts()} Tests: {len(selected)}  |  FC: {args.fc}  CC: {args.cc}  Mode: {args.run} |  Build type: {args.mode}  |  INT8: {'ON' if args.int8 else 'OFF'}")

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
        "cmake", "-G", "Ninja", "-S", str(TEST_DIR), "-B", str(BUILD_DIR),
        f"-DCMAKE_BUILD_TYPE={_bt}",
        f"-DFC_COMPILER={fc_short}",
        f"-DCMAKE_Fortran_COMPILER={args.fc}",
        f"-DCMAKE_CXX_COMPILER={args.cc}",
    ]
    cfg_cmd.append(f"-DINT8={'ON' if args.int8 else 'OFF'}")
    if args.int8:
        cfg_cmd.append("-DREAL8=ON")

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

    t0 = time.time()
    code, lines = cmake(cfg_cmd, build_env, log_cb=log_cfg)
    cfg_time = time.time() - t0
    if code != 0:
        print(f"{ts()} {red('CONFIGURE FAILED')}")
        for l in lines[-20:]:
            print(f"  {l}");
        sys.exit(1)
    print(f"{ts()} {green('OK')} Configure ({cfg_time:.1f}s)")
    import glob
    for f in glob.glob(str(BUILD_DIR / "gen" / "*" / "build.log")):
        os.remove(f)
    # Remove empty gen dirs left behind by failed convert targets.
    # Some contain only an empty modules/ subdir — strip those too.
    def _is_dir_empty(path: Path) -> bool:
        for child in path.iterdir():
            if child.is_dir():
                if not _is_dir_empty(child):
                    return False
            else:
                return False
        return True
    for d in sorted(glob.glob(str(BUILD_DIR / "gen" / "*"))):
        p = Path(d)
        if p.is_dir() and p.exists() and _is_dir_empty(p):
            import shutil
            shutil.rmtree(p)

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
            txt = TEST_DIR / f"{t}_{fc_short}{int8_suffix}.txt"
            if txt.is_file():
                cached_tests.add(t)
            else:
                build_fort.append(t)

        targets = (
            [f"f2c_{t}_{fc_short}" for t in build_fort] +
            [f"f2c_{t}_cpp" for t in todo]
        )
        print(f"fort cached={len(cached_tests)}, need_build={len(set(todo) - cached_tests)}")

    # ── Compute blacklisted targets ────────────────────────────
    other_skip = (set(active) - set(todo)) if args.run != "fort" else set()

    if args.dry_run:
        n_build = len(targets)
        n_total = len(selected)
        n_skip_total = n_total - n_build
        print(f"  Mode:      {args.run}")
        print(f"  Tests:     {n_total}")
        print(f"  Build:     {n_build}")
        print(f"  Skip:      {n_skip_total}")
        print(f"  Targets:   {len(selected)} active, {len(skipped)} blacklisted")
        sys.exit(0)

    # ── Report skipped (with sequence numbers) ─────────────────
    all_skipped = list(skipped) + list(other_skip)
    n_skip = len(all_skipped)
    w_skip = len(str(n_skip)) if n_skip else 1
    for i, t in enumerate(all_skipped, 1):
        print(f"{ts()} [{i:>{w_skip}}/{n_skip}] {yellow('SKIP')} {t}", flush=True)

    if not targets:
        print(f"{ts()} {yellow('No targets to build')}")
        return

    # ── Build targets (single batch, progress from cmake_build.log) ──
    # Ninja: always keep going through failures (like old Make -k behavior)
    batch_cmd = ["ninja", "-k", "0"]
    if args.jobs > 1:
        batch_cmd.extend(["-j", str(args.jobs)])
    if args.verbose:
        batch_cmd.append("-v")
    batch_cmd.extend(targets)

    log_build(f"{ts()} ninja command: " + " ".join(batch_cmd))
    ninja_env = {**build_env}
    if args.verbose:
        ninja_env["VERBOSE"] = "1"
    # ── 实时进度跟踪：Linking=完成，FAILED=失败，sweep补漏 ──
    n_total = len(targets)
    n_ok = n_fail = 0
    reported: set[tuple[str, str]] = set()
    try:
        _term_w = os.get_terminal_size().columns
    except OSError:
        _term_w = 80

    def _pbar(pct: int) -> str:
        w = 10
        f = w * pct // 100
        return "[" + "#" * f + "." * (w - f) + "]"

    def _report_ok(name: str, kind: str) -> None:
        """Linking 出现即认为完成，计数器+1。"""
        nonlocal n_ok
        key = (name, kind)
        if key in reported:
            return
        reported.add(key)
        n_ok += 1
        pct = (n_ok + n_fail) * 100 // n_total
        cnt = f"[{green(n_ok)}/{red(n_fail)}/{n_total}]"
        bar = _pbar(pct)
        visible = f"{ts()} {cnt} {bar} {pct}% {green(f'Building {name}')}"
        plain = re.sub(r'\033\[[0-9;]*m', '', visible)
        pad = _term_w - len(plain)
        if pad < 1:
            pad = 1
        print("\r" + visible + " " * pad, end="", flush=True)

    def _report_fail(name: str, kind: str) -> None:
        """FAILED 上报：若已从 Linking 报过 OK 则撤回，再报 FAIL。"""
        nonlocal n_ok, n_fail
        key = (name, kind)
        if key in reported:
            reported.discard(key)
            n_ok -= 1
        reported.add(key)
        n_fail += 1
        pct = (n_ok + n_fail) * 100 // n_total
        cnt = f"[{green(n_ok)}/{red(n_fail)}/{n_total}]"
        bar = _pbar(pct)
        visible = f"{ts()} {cnt} {bar} {pct}% {red('FAIL')} {kind} {name}"
        plain = re.sub(r'\033\[[0-9;]*m', '', visible)
        pad = _term_w - len(plain)
        if pad < 1:
            pad = 1
        print("\r" + visible + " " * pad, flush=True)

    t1 = time.time()
    p = subprocess.Popen(batch_cmd, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, cwd=BUILD_DIR,
                         env=ninja_env)
    for raw_line in p.stdout:
        line = raw_line.decode('utf-8', errors='replace').rstrip()
        log_build(line)

        # Linking Fortran executable gen/<name>/f2c_<name>_<fc> → done
        m_fort = re.search(r"Linking Fortran executable gen/(\S+?)/f2c_\1_" +
                           re.escape(fc_short) + r"\b", line)
        if m_fort:
            _report_ok(m_fort.group(1), "Fortran")
            continue

        # Linking CXX executable gen/<name>/f2c_<name>_cpp → done
        m_cpp = re.search(r"Linking CXX executable gen/(\S+?)/f2c_\1_cpp\b", line)
        if m_cpp:
            _report_ok(m_cpp.group(1), "C++")
            continue

        # FAILED: — 撤回 OK（如有），报 FAIL
        if line.startswith("FAILED:"):
            fp = line[len("FAILED:"):].strip().split()[0] if len(line) > 7 else ""
            if not fp:
                continue
            if "/gen/" in fp or fp.startswith("gen/"):
                m = re.search(r"(?:^|/)gen/(\w+)/", fp)
                if m:
                    name = m.group(1)
                    # Determine if target inside gen/ is C++ or Fortran
                    if fp.endswith("_cpp") or re.search(r"f2c_\w+_cpp(?:\b|/)", fp):
                        _report_fail(name, "C++")
                    else:
                        _report_fail(name, "Fortran")
            elif re.search(r"f2c_(\w+)_cpp\.dir", fp):
                m = re.search(r"f2c_(\w+)_cpp", fp)
                if m:
                    _report_fail(m.group(1), "C++")
            elif re.search(r"f2c_(\w+)_" + re.escape(fc_short) + r"\.dir", fp):
                m = re.search(r"f2c_(\w+)_" + re.escape(fc_short), fp)
                if m:
                    _report_fail(m.group(1), "Fortran")
    p.wait()
    # 清掉最后的 "Building xxx" 行
    print('\r')

    # 扫描产物：未报告的 target 按产物存在判定
    for t in targets:
        lp, name = _target_label(t, fc_short)
        if (name, lp) in reported:
            continue
        art = None
        if lp == "C++":
            art = BUILD_DIR / "gen" / name / f"f2c_{name}_cpp"
        elif lp == "Fortran":
            art = BUILD_DIR / "gen" / name / f"f2c_{name}_{fc_short}"
        ok = bool(art and art.exists())
        reported.add((name, lp))
        if ok:
            n_ok += 1
        else:
            n_fail += 1
        pct = (n_ok + n_fail) * 100 // n_total
        cnt = f"[{green(n_ok)}/{red(n_fail)}/{n_total}]"
        bar = _pbar(pct)
        status = green('OK BUILD') if ok else f"{red('FAIL')} {lp}"
        visible = f"\r{ts()} {cnt} {bar} {pct}% {status} {name}"
        plain = re.sub(r'\033\[[0-9;]*m', '', visible)
        pad = _term_w - len(plain)
        if pad < 1:
            pad = 1
        print(visible + " " * pad, end="", flush=True)

    build_time = time.time() - t1
    print(f"{ts()} {green('OK Build')} ({build_time:.1f}s)")

    # 从产物文件构建 ok_list / fail_list
    ok_list = []
    fail_list = []
    for t in targets:
        lp, name = _target_label(t, fc_short)
        if lp == "f2c":
            continue
        art = None
        if lp == "C++":
            art = BUILD_DIR / "gen" / name / f"f2c_{name}_cpp"
        elif lp == "Fortran":
            art = BUILD_DIR / "gen" / name / f"f2c_{name}_{fc_short}"
        if art and art.exists():
            ok_list.append(t)
        else:
            fail_list.append(t)

    # Determine which tests built successfully
    if args.run == "diff":
        fort_built = {t.removeprefix("f2c_").removesuffix(f"_{fc_short}") for t in ok_list
                      if t.endswith(f"_{fc_short}")}
        fort_built |= cached_tests
        cpp_built = {t.removeprefix("f2c_").removesuffix("_cpp") for t in ok_list
                     if t.endswith("_cpp")}
        test_names = sorted(fort_built & cpp_built)
    else:
        test_names = [t for t in todo if f"f2c_{t}_{fc_short}" in ok_list
                      or f"f2c_{t}_cpp" in ok_list
                      or f"f2c_{t}_convert" in ok_list]
    build_time = time.time() - t0 - cfg_time

    # ── Run executables and save / compare output ──────────────
    passed = []
    diffs = []
    
    if args.run in ("fort", "diff"):
        # Run Fortran executables and save output to cache
        test_iter = todo if args.run == "fort" else test_names
        saved = 0
        for t in test_iter:
            cache_path = TEST_DIR / f"{t}_{fc_short}{int8_suffix}.txt"
            if args.run == "diff" and cache_path.exists():
                continue  # already cached
            exe = BUILD_DIR / "gen" / t / f"f2c_{t}_{fc_short}"
            if exe.is_file():
                try:
                    r = subprocess.run([str(exe)], capture_output=True, text=True,
                                      errors="replace",
                                      timeout=10, stdin=subprocess.DEVNULL,
                                      cwd=BUILD_DIR)
                    output = r.stdout
                    if r.stderr:
                        output += "\n" + r.stderr
                    cache_path.write_text(output, encoding="utf-8")
                    saved += 1
                    if args.run == "fort":
                        print(f"  {green(f'Saved {t}_{fc_short}{int8_suffix}.txt')}")
                except Exception as e:
                    print(f"  {red(f'FAIL {t}: {e}')}")
        if saved:
            msg = f"{saved} output files saved" if args.run == "fort" else f"Cached {saved} Fortran output file(s) for future runs"
            color = green if args.run == "fort" else yellow
            print(f"  {color(msg)}", end="", flush=True)
        print()

    if args.run == "diff" and test_names:
        print()
        print(f"{ts()} {bold('Running ctest...')}")
        t2 = time.time()
        ctest_cmd = ["ctest", "--test-dir", str(BUILD_DIR)]
        if args.jobs > 1:
            ctest_cmd.extend(["-j", str(args.jobs)])
        pattern = "|".join(f"^{tn}$" for tn in test_names)
        ctest_cmd.extend(["-R", pattern])

        ctest_log = BUILD_DIR / "ctest_output.log"
        cf = open(ctest_log, "w", encoding="utf-8", buffering=1)
        cf.write(f"Command: {' '.join(ctest_cmd)}\n\n")

        p_ctest = subprocess.Popen(ctest_cmd, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, cwd=BUILD_DIR, text=True, bufsize=1)
        ct_pass = ct_diff = 0
        ct_total = len(test_names)
        for line in p_ctest.stdout:
            line = line.rstrip()
            cf.write(line + "\n")
            is_pass = " Passed " in line
            is_diff = "***Failed" in line
            if is_pass:
                ct_pass += 1
            elif is_diff:
                ct_diff += 1
            else:
                continue
            m = re.search(r'Test\s+#\d+:\s+(\S+)', line)
            name = m.group(1) if m else ""
            pct = (ct_pass + ct_diff) * 100 // ct_total
            cnt = f"[{green(ct_pass)}/{red(ct_diff)}/{ct_total}]"
            bar = _pbar(pct)
            status = f"{green('PASS')}" if is_pass else f"{red('DIFF')}"
            visible = f"{ts()} {cnt} {bar} {pct}% {status} {name}"
            plain = re.sub(r'\033\[[0-9;]*m', '', visible)
            pad = _term_w - len(plain)
            if pad < 1:
                pad = 1
            line_out = "\r" + visible + " " * pad
            print(line_out, end="\n" if is_diff else "", flush=True)
        p_ctest.wait()
        cf.close()
        ctest_time = time.time() - t2

        passed = []  # kept for summary table
        diffs = []
        if ct_pass:
            print(f"{ts()} {green(f'{ct_pass}/{ct_total} tests passed')} ({ctest_time:.1f}s)")
        if ct_diff:
            print(f"{ts()} {red(f'{ct_diff}/{ct_total} tests DIFFER')}")

    # ── Phase timing summary ───────────────────────────────────
    total_time = time.time() - t0
    print(f"{ts()} {'─' * 42}")
    print(f"{ts()} {'Phase':<20} {'Time':>8}")
    print(f"{ts()} {'─' * 28}")
    print(f"{ts()} {'Configure':<20} {cfg_time:>8.1f}s")
    if targets:
        print(f"{ts()} {'Build':<20} {build_time:>8.1f}s")
    if args.run == "diff" and test_names:
        print(f"{ts()} {'CTest':<20} {ctest_time:>8.1f}s")
    print(f"{ts()} {'─' * 28}")
    print(f"{ts()} {green(bold('Total')):<20} {green(bold(f'{total_time:.1f}s')):>8}")
    print(f"{ts()} {'─' * 42}")

    # ── Summary ────────────────────────────────────────────────
    sep_s = "-" * 55
    total_skip = len(skipped) + len(other_skip)
    
    if args.run == "diff":
        n_pass = ct_pass if 'ct_pass' in dir() else 0
        n_diff = ct_diff if 'ct_diff' in dir() else 0
        n_fail_build = n_total - len(ok_list) if targets else 0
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
    
    has_diff = bool(diffs)
    if fail_list or has_diff:
        sys.exit(1)
    sys.exit(0)

if __name__ == "__main__":
    main()
