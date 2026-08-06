#!/usr/bin/env python3
"""
DeepF2C Test Runner

Usage:
  python run.py                              # 4 configs: ifort+i4, ifort+i8, gfortran+i4, gfortran+i8
  python run.py <test> ...                 # specific tests
  python run.py --fc gfortran              # only gfortran (both i4+i8)
  python run.py -j4                        # parallel build
  python run.py --filter common            # filter by name
  python run.py -i 8                       # only 8-byte configs
  python run.py                            # run + auto-generate todo.md
  python run.py --update-only              # generate todo.md from existing logs, skip tests
  python run.py --fix                      # run + update + auto-fix via tdd_loop.py
  python run.py --dry-run                  # print target counts, skip build
"""

import sys, subprocess, argparse, time, os, json, re
from datetime import datetime
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEST_DIR = PROJECT_ROOT / "tests"
SINGLE_DIR = TEST_DIR / "e2e_single"
MULTI_DIR = TEST_DIR / "e2e_multi"
CONVERT_DIR = TEST_DIR / "convert_only"
BUILD_DIR = PROJECT_ROOT / "build_test"  # default, overridable via --build-dir
BLACKLIST_PATH = TEST_DIR / "blacklist.json"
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

def _find_source(name: str) -> Optional[Path]:
    """Return the Fortran source path for a test across the category dirs."""
    for ext in FORTRAN_EXTS:
        for d in (SINGLE_DIR, CONVERT_DIR):
            p = d / f"{name}{ext}"
            if p.is_file():
                return p
    d = MULTI_DIR / name
    if d.is_dir():
        for ext in FORTRAN_EXTS:
            for f in d.rglob(f"*{ext}"):
                if f.is_file():
                    return f
    return None

def _txt_path(name: str, fc_short: str, int8_suffix: str) -> Path:
    """Path of the cached Fortran output .txt — centralized in tests/cache/."""
    return TEST_DIR / "cache" / f"{name}_{fc_short}{int8_suffix}.txt"

def discover_tests() -> list[str]:
    tests: set[str] = set()
    for d in (SINGLE_DIR, CONVERT_DIR):
        if not d.is_dir():
            continue
        for entry in d.iterdir():
            if entry.suffix.lower() in FORTRAN_EXTS:
                tests.add(entry.stem)
    if MULTI_DIR.is_dir():
        for entry in MULTI_DIR.iterdir():
            if entry.is_dir() and (entry / "CMakeLists.txt").exists():
                tests.add(entry.name)
    return sorted(tests)

def is_convert_only(name: str) -> bool:
    """True if the test is a convert-only test (CONVERT_ONLY marker).

    Convert-only tests are converted by the pipeline but NOT runnable on their
    own (e.g. a BLOCK DATA unit).  Correctness is verified by ``CHECK:``
    structural assertions (see scripts/util/f2c_check.py) instead of a
    run-and-diff comparison.
    """
    src = _find_source(name)
    return bool(src) and "CONVERT_ONLY" in src.read_text(errors="replace")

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


# ═══════════════════════════════════════════════════════════════
# todo.md 生成（原 tdd_loop.py 搬入）
# ═══════════════════════════════════════════════════════════════

def _todo_parse_ctest_output(log_path: Path) -> dict[str, str]:
    """Extract test results from ctest_output.log. Returns {name: 'pass'|'diff'}."""
    if not log_path.is_file():
        return {}
    results: dict[str, str] = {}
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.search(r"Test #\d+: (\S+)\s+\.+?\s+Passed\s", line)
        if m:
            results[m.group(1)] = "pass"
            continue
        m = re.search(r"Test\s+#\d+: (\S+)\s+\.+\*+\*+\*Failed\s", line)
        if m:
            results[m.group(1)] = "diff"
            continue
    return results


def _todo_parse_build_status(build_log_path: Path) -> dict[str, str]:
    """Extract build results from cmake_build.log. Returns {name: 'pass'|'fail_cpp'|'fail_f2c'}."""
    if not build_log_path.is_file():
        return {}
    text = build_log_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    all_targets: set[str] = set()
    for line in lines:
        if "ninja command:" in line:
            for m in re.finditer(r"\bf2c_(\w+)_cpp\b", line):
                all_targets.add(m.group(1))
            break
    if not all_targets:
        return {}
    fail_f2c: set[str] = set()
    fail_cpp: set[str] = set()

    # ── Primary signal: scan for explicit [F2C_ERROR] markers ──
    #    The build log has lines like:
    #      [f2c] test_name
    #      ...
    #      [F2C_ERROR] N conversion error(s)
    #    We track the current [f2c] test name to associate errors.
    current_f2c_test: Optional[str] = None
    for line in lines:
        m_f2c = re.search(r"\[f2c\]\s+(\S+)", line)
        if m_f2c:
            current_f2c_test = m_f2c.group(1)
            continue
        if "[F2C_ERROR]" in line and current_f2c_test:
            fail_f2c.add(current_f2c_test)

    # ── Fallback: scan FAILED: lines ──
    #    The file extension in the first output path reliably tells us
    #    which build step failed (no need for file-existence heuristics):
    #      gen/xxx/xxx.cpp      → convert step (pipeline didn't produce .cpp)  → fail_f2c
    #      gen/xxx/xxx.cpp.o    → C++ compile step (g++ errored)              → fail_cpp
    #    Multi-file tests (e.g. ext_func_temp_type) generate files like
    #    main.cpp, not {name}.cpp — file-existence checks are unreliable.
    for line in lines:
        if line.startswith("FAILED:"):
            remainder = line[len("FAILED:"):].strip()
            first_path = remainder.split()[0] if remainder else ""
            m = re.search(r"(?:^|/)gen/(\w+)/(\w+)(\.cpp(?:\.o)?)", first_path)
            if m:
                name = m.group(1)
                if name in fail_f2c:
                    continue    # already classified by [F2C_ERROR] marker
                if m.group(3) == ".cpp.o":
                    fail_cpp.add(name)
                else:
                    # .cpp (without .o) means the convert step failed
                    fail_f2c.add(name)
                continue
            m = re.search(r"\bf2c_(\w+)_cpp\b", first_path)
            if m:
                if m.group(1) not in fail_f2c:
                    fail_cpp.add(m.group(1))
                continue
            if "/" in first_path:
                dir_name = first_path.split("/")[0]
                if dir_name in all_targets and dir_name not in fail_f2c:
                    fail_cpp.add(dir_name)
    results: dict[str, str] = {}
    for name in all_targets:
        if name in fail_f2c:
            results[name] = "fail_f2c"
        elif name in fail_cpp:
            results[name] = "fail_cpp"
        else:
            results[name] = "pass"
    return results


def _todo_build_dir_config(bd: Path) -> str:
    name = bd.name
    if name.startswith('build_test_'):
        return name[len('build_test_'):]
    return name


def _todo_aggregate_all(fc_filter: Optional[str] = None,
                        int8_filter: Optional[bool] = None) -> dict:
    """Scan matching build_test* dirs → {stem: {build: {cfg: status}, test: {cfg: status}}}.

    Args:
        fc_filter: if set, only scan dirs matching this compiler (e.g. 'gfortran')
        int8_filter: True=only i8, False=only i4, None=both
    """
    agg: dict = {}
    for bd in sorted(PROJECT_ROOT.glob('build_test*')):
        if not bd.is_dir():
            continue
        config = _todo_build_dir_config(bd)
        # Apply filters
        if fc_filter is not None and not config.endswith(fc_filter):
            continue
        if int8_filter is True and not config.startswith('i8'):
            continue
        if int8_filter is False and not config.startswith('i4'):
            continue
        build_res = _todo_parse_build_status(bd / 'cmake_build.log')
        test_res = _todo_parse_ctest_output(bd / 'ctest_output.log')
        for stem, status in build_res.items():
            agg.setdefault(stem, {}).setdefault('build', {})[config] = status
        for stem, status in test_res.items():
            agg.setdefault(stem, {}).setdefault('test', {})[config] = status
    return agg


def _todo_worst_status(entry: dict) -> str:
    for cfg, st in entry.get('build', {}).items():
        if st == 'fail_f2c': return 'fail_f2c'
    for cfg, st in entry.get('build', {}).items():
        if st == 'fail_cpp': return 'fail_cpp'
    for cfg, st in entry.get('test', {}).items():
        if st == 'diff': return 'diff'
    return 'pass'


def _todo_failing_configs(entry: dict, status: str) -> list[str]:
    cfgs: set[str] = set()
    for cfg, st in entry.get('build', {}).items():
        if st == status: cfgs.add(cfg)
    for cfg, st in entry.get('test', {}).items():
        if st == status: cfgs.add(cfg)
    return sorted(cfgs)


def _todo_passing_configs(entry: dict) -> list[str]:
    cfgs: set[str] = set()
    for cfg, st in entry.get('test', {}).items():
        if st == 'pass': cfgs.add(cfg)
    for cfg, st in entry.get('build', {}).items():
        if st == 'pass' and cfg not in entry.get('test', {}): cfgs.add(cfg)
    return sorted(cfgs)


def _generate_todo(fc_filter: Optional[str] = None,
                   int8_filter: Optional[bool] = None,
                   unit_failures: Optional[list[str]] = None) -> None:
    """Regenerate todo.md from matching build_test* directories.

    Preserves existing item order within each section (user may have manually
    reordered). Adds a PASS section with [x]. Adds a pytest unit-test failure
    section from ``unit_failures``. Keeps all manual sections (everything
    after the auto-generated sections) intact.

    Args:
        fc_filter: if set, only scan dirs for this compiler
        int8_filter: True=only i8, False=only i4, None=both
        unit_failures: pytest node IDs that failed (e.g. from _run_unit_tests)
    """
    unit_failures = unit_failures or []
    agg = _todo_aggregate_all(fc_filter, int8_filter)
    if not agg:
        print(f"{ts()} {red('ERROR')}: No build_test* directories with results found — preserving existing todo.md.")
        # Still try to preserve existing content
        if todo_path.is_file():
            print(f"{ts()} Keeping existing {todo_path}")
        return

    todo_path = PROJECT_ROOT / 'todo.md'

    # ── 1. Parse existing todo: per-section stem→line mapping + manual tail ──
    existing_order: dict[str, dict[str, str]] = {
        'fail_f2c': {}, 'fail_cpp': {}, 'diff': {}, 'pass': {}, 'unit': {},
    }
    manual_tail = ""

    if todo_path.is_file():
        existing_text = todo_path.read_text(encoding="utf-8")
        lines = existing_text.split('\n')

        section_keywords = {
            'FAIL(f2c)': 'fail_f2c',
            'FAIL(CPP)': 'fail_cpp',
            'DIFF': 'diff',
            'Unit 测试失败': 'unit',
        }
        # Also match PASS / 通过
        current_section: str | None = None
        in_auto = False
        auto_end = len(lines)

        for i, line in enumerate(lines):
            m = re.match(r'^###\s+(.+)', line)
            if m:
                title = m.group(1)
                matched = False
                for kw, key in section_keywords.items():
                    if kw in title:
                        current_section = key
                        in_auto = True
                        matched = True
                        break
                if not matched and ('通过' in title or 'PASS' in title):
                    current_section = 'pass'
                    in_auto = True
                    matched = True
                if not matched and in_auto:
                    # First manual section after auto sections → stop
                    auto_end = i
                    break
            elif (m2 := re.match(r'^\s*-\s+\[[ x]\]\s+(\S+)', line)) and in_auto and current_section:
                existing_order[current_section][m2.group(1)] = line

        manual_tail = '\n'.join(lines[auto_end:])

    # ── 2. Compute current category for tested stems ──
    cat_stems: dict[str, list[str]] = {
        'fail_f2c': [], 'fail_cpp': [], 'diff': [], 'pass': [],
    }
    for stem in sorted(agg):
        ws = _todo_worst_status(agg[stem])
        cat = ws if ws in cat_stems else 'pass'
        cat_stems[cat].append(stem)

    all_tested = set(agg.keys())

    # ── 3. Merge: preserve existing order, append new, keep untested stems in place ──
    merged: dict[str, list[str]] = {}
    for cat in cat_stems:
        old_stems = list(existing_order[cat].keys())
        new_set = set(cat_stems[cat])
        # Keep stems that belong here from new results OR were in old and weren't tested
        merged[cat] = [s for s in old_stems if s in new_set or s not in all_tested] + sorted(new_set - set(old_stems))

    # pytest unit failures: keep still-failing old entries in place, append new
    old_unit = list(existing_order['unit'].keys())
    merged_unit = [s for s in old_unit if s in unit_failures] + \
                  [s for s in unit_failures if s not in old_unit]

    # ── 4. Build content ──
    total = sum(len(v) for v in merged.values())
    cfg_list = sorted(set(
        _todo_build_dir_config(bd) for bd in PROJECT_ROOT.glob('build_test*') if bd.is_dir()))

    def _stem_line(stem: str, cat: str) -> str:
        if stem not in agg:
            # Untested stem — preserve original line text (annotations etc.)
            old_line = existing_order.get(cat, {}).get(stem)
            if old_line:
                # Check if old line has annotations beyond "[ ] stem_name"
                stripped = old_line.strip()
                # Extract stem name and see if there's trailing text
                m_trail = re.match(r'-\s+\[[ x]\]\s+\S+\s*(.*)', stripped)
                if m_trail and m_trail.group(1).strip():
                    # Has trailing annotations — preserve it
                    return old_line.rstrip('\n') + '\n'
                # Otherwise, add a generic annotation based on section
                suffix = {'fail_f2c': '(测试案例 f2c 失败)', 'fail_cpp': '(测试案例 BUILD 失败)',
                          'diff': '(测试案例 DIFF 失败)'}.get(cat, '')
                checkbox = '[x]' if cat == 'pass' else '[ ]'
                return f" - {checkbox} {stem} {suffix}\n" if suffix else f" - {checkbox} {stem}\n"
            return f" - {'[x]' if cat == 'pass' else '[ ]'} {stem}\n"
        entry = agg[stem]
        if cat == 'fail_f2c':
            cfgs = _todo_failing_configs(entry, 'fail_f2c')
            return f" - [ ] {stem} [f2c: {', '.join(cfgs)}] (测试案例 f2c 失败)\n"
        if cat == 'fail_cpp':
            cfgs = _todo_failing_configs(entry, 'fail_cpp')
            return f" - [ ] {stem} [build: {', '.join(cfgs)}] (测试案例 BUILD 失败)\n"
        if cat == 'diff':
            cfgs = _todo_failing_configs(entry, 'diff')
            pass_part = ''
            pc = _todo_passing_configs(entry)
            if pc:
                pass_part = f" [PASS: {', '.join(pc)}]"
            return f" - [ ] {stem} [DIFF: {', '.join(cfgs)}]{pass_part} (测试案例 DIFF 失败)\n"
        # pass
        return f" - [x] {stem}\n"

    lines = [
        "# DeepF2C 待办列表\n\n",
        f"> 更新: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | 自动生成: `python3 run.py --update-only`\n",
        f"> 来源配置: {', '.join(cfg_list)}\n\n",
        "**状态标记**: ` - [ ]` 待修复 | `[x]` 已完成\n\n",
        "## 统计\n\n",
        "| 状态 | 数量 |\n",
        "|------|------|\n",
        f"| ❌ 编译失败 FAIL(f2c) | {len(merged['fail_f2c'])} |\n",
        f"| ❌ 编译失败 FAIL(CPP) | {len(merged['fail_cpp'])} |\n",
        f"| ⚠ 输出不一致 (DIFF) | {len(merged['diff'])} |\n",
        f"| ✅ 通过 (PASS) | {len(merged['pass'])} |\n",
        f"| ❌ Unit 测试失败 (pytest) | {len(merged_unit)} |\n",
        f"| **总计** | **{total}** |\n\n",
        "### ❌ 编译失败 FAIL(f2c)\n\n",
        "> Fortran→C++ 转换错误\n\n",
    ]

    if merged['fail_f2c']:
        for t in merged['fail_f2c']:
            lines.append(_stem_line(t, 'fail_f2c'))
    else:
        lines.append("_(无)_\n")

    lines.append("\n### ❌ 编译失败 FAIL(CPP)\n\n> C++ 编译错误\n\n")
    if merged['fail_cpp']:
        for t in merged['fail_cpp']:
            lines.append(_stem_line(t, 'fail_cpp'))
    else:
        lines.append("_(无)_\n")

    lines.append("\n### ⚠ 输出不一致 (DIFF)\n\n> C++ 输出与 Fortran 基准对比不一致\n\n")
    if merged['diff']:
        for t in merged['diff']:
            lines.append(_stem_line(t, 'diff'))
    else:
        lines.append("_(无)_\n")

    lines.append("\n### ✅ 通过 (PASS)\n\n> 已通过所有测试\n\n")
    if merged['pass']:
        for t in merged['pass']:
            lines.append(_stem_line(t, 'pass'))
    else:
        lines.append("_(无)_\n")

    lines.append("\n### ❌ Unit 测试失败 (pytest)\n\n> pytest 单元测试失败\n\n")
    if merged_unit:
        for t in merged_unit:
            lines.append(f" - [ ] {t} (单元测试失败)\n")
    else:
        lines.append("_(无)_\n")

    content = "".join(lines)

    # ── 5. Append all manual sections (unchanged) ──
    if manual_tail:
        content += "\n" + manual_tail

    todo_path.write_text(content, encoding="utf-8")

    n_pass = len(merged['pass'])
    n_fail = total - n_pass
    print(f"{ts()} Generated {todo_path} (scan all build_test* dirs)")
    print(f"{ts()}   FAIL: {n_fail}, PASS: {n_pass}")


def _update_todo_and_exit(fc_filter=None, int8_filter=None) -> None:
    """Regenerate todo.md and exit."""
    _generate_todo(fc_filter, int8_filter)
    sys.exit(0)


def _run_unit_tests() -> tuple[int, int, list[str]]:
    """Run the pytest unit tests (tests/unit/).

    Returns (passed, failed, failed_node_ids).
    """
    cmd = [sys.executable, "-m", "pytest", str(TEST_DIR / "unit"),
           "-q", "-p", "no:cacheprovider", "--no-cov"]
    print(f"\n{ts()} {bold('Running unit tests (pytest)...')}")
    t = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=PROJECT_ROOT)
    out = (r.stdout or "") + (r.stderr or "")
    m_pass = re.search(r"(\d+) passed", out)
    m_fail = re.search(r"(\d+) failed", out)
    passed = int(m_pass.group(1)) if m_pass else 0
    failed = int(m_fail.group(1)) if m_fail else 0
    failed_ids = [m.group(1) for m in (re.match(r"FAILED\s+(\S+)", line)
                                       for line in out.splitlines())
                  if m is not None]
    elapsed = time.time() - t
    if failed:
        print(f"{ts()} {red(f'Unit: {passed} passed, {failed} failed')} ({elapsed:.1f}s)")
        for line in out.splitlines():
            if "FAILED" in line:
                print(f"  {line}")
    else:
        print(f"{ts()} {green(f'Unit: {passed} passed')} ({elapsed:.1f}s)")
    return passed, failed, failed_ids


def main():
    p = argparse.ArgumentParser(description="DeepF2C Test Runner")
    p.add_argument("names", nargs="*", help="Test names (default: all)")
    p.add_argument("-j", "--jobs", type=int, default=16, help="Parallel jobs (default: 20)")
    p.add_argument("--filter", default="", help="Filter by name substring")
    p.add_argument("-i", type=int, choices=[4, 8], help="Integer size filter: 4 or 8 (default: both)")
    p.add_argument("--fc", "--fortran-compiler", dest="fc", default=None,
                   help="Fortran compiler (default: both ifort and gfortran)")
    p.add_argument("--cc", "--cpp-compiler", dest="cc", default="g++")
    p.add_argument("--mode", "-m", choices=["debug", "release", "d", "r"],
                   default="release", help="Build type: debug/release (default: release)")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="Show full compiler commands in build output")
    p.add_argument("--dry-run", action="store_true",
                   help="Print target counts and exit without building")
    p.add_argument("--update-only", action="store_true",
                   help="Regenerate todo.md from existing logs, skip tests")
    p.add_argument("--fix", action="store_true",
                   help="Run all configs, generate todo.md, then auto-fix via tdd_loop.py")
    p.add_argument("--agent", default=None,
                   help="Agent profile name passed to tdd_loop.py (default: config.json first profile)")
    args = p.parse_args()

    def _int8(val: Optional[int]) -> bool:
        """Convert -i value to bool for _run_single_config."""
        return val == 8 if val is not None else False

    def _i8_filter(val: Optional[int]) -> Optional[bool]:
        """Convert -i value to int8_filter for todo generation."""
        return None if val is None else (val == 8)

    # ── Single-config path: --fc and/or -i explicitly given ──
    unit_passed = unit_failed = 0
    unit_failures: list[str] = []
    if not args.names and not args.filter and not args.update_only and not args.dry_run:
        unit_passed, unit_failed, unit_failures = _run_unit_tests()

    if args.fc is not None:
        rc = 0
        if not args.update_only:
            rc = _run_single_config(args.fc, _int8(args.i), args, update_only=False,
                                    unit=(unit_passed, unit_failed))
        # Always regenerate todo.md after running tests (unless --update-only, in
        # which case we skip tests and just regenerate)
        _generate_todo(fc_filter=args.fc, int8_filter=_i8_filter(args.i),
                       unit_failures=unit_failures)
        if args.fix:
            tdd_cmd = [sys.executable or 'python3', str(PROJECT_ROOT / 'scripts' / 'tdd_loop.py')]
            if args.agent:
                tdd_cmd += ['--agent', args.agent]
            subprocess.run(tdd_cmd, cwd=PROJECT_ROOT)
        sys.exit(1 if (rc or unit_failed) else 0)

    # ── --update-only: regenerate todo.md from existing logs ──
    if args.update_only:
        _generate_todo(fc_filter=args.fc, int8_filter=_i8_filter(args.i),
                       unit_failures=unit_failures)
        sys.exit(0)

    # ── Default: run all 4 configs ──
    int8_modes = [False, True]
    if args.i == 8:
        int8_modes = [True]
    elif args.i == 4:
        int8_modes = [False]
    fc_list = ['ifort', 'gfortran']

    exit_codes = []
    for int8 in int8_modes:
        for fc in fc_list:
            print(f"\n{'='*60}")
            print(f"{ts()} Config: {fc} INT8={'ON' if int8 else 'OFF'}")
            print(f"{'='*60}")
            rc = _run_single_config(fc, int8, args, update_only=False,
                                    unit=(unit_passed, unit_failed))
            exit_codes.append(rc)

    # Always regenerate todo.md after running all configs
    _generate_todo(fc_filter=args.fc, int8_filter=_i8_filter(args.i),
                   unit_failures=unit_failures)

    if args.fix:
        tdd_cmd = [sys.executable or 'python3', str(PROJECT_ROOT / 'scripts' / 'tdd_loop.py')]
        if args.agent:
            tdd_cmd += ['--agent', args.agent]
        subprocess.run(tdd_cmd, cwd=PROJECT_ROOT)

    if any(exit_codes) or unit_failed:
        sys.exit(1)
    sys.exit(0)

def _run_single_config(fc: str, int8: bool, args, update_only: bool = False,
                       unit=(0, 0)) -> int:
    """Run tests for one (fc, int8) combination. Returns exit code."""
    int8_suffix = "_i8" if int8 else "_i4"
    fc_short = compiler_short(fc)
    BUILD_DIR = PROJECT_ROOT / f"build_test{int8_suffix}_{fc_short}"
        
    blacklist = load_blacklist()
    bl = blacklist.get(fc_short, set())

    all_tests = discover_tests()
    if args.names:
        selected = [t for t in all_tests if t in args.names]
        missing = set(args.names) - set(selected)
        if missing:
            print(f"{ts()} {red('ERROR')}: test(s) not found: {', '.join(missing)}")
            return 1
    else:
        selected = all_tests

    if args.filter:
        selected = [t for t in selected if args.filter.lower() in t.lower()]

    active   = [t for t in selected if t not in bl]
    skipped  = [t for t in selected if t in bl]

    if BUILD_DIR.exists():
        import shutil
        shutil.rmtree(BUILD_DIR, ignore_errors=True)

    build_env = intel_env()

    print(f"{ts()} {bold('DeepF2C Test Runner')}")
    print(f"{ts()} Tests: {len(selected)}  |  FC: {fc}  CC: {args.cc}  |  Build type: {args.mode}  |  INT8: {'ON' if int8 else 'OFF'}")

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
        f"-DCMAKE_Fortran_COMPILER={fc}",
        f"-DCMAKE_CXX_COMPILER={args.cc}",
    ]
    cfg_cmd.append(f"-DINT8={'ON' if int8 else 'OFF'}")
    if int8:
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
        return 1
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

    # ── Determine targets (always diff mode) ───────────────────
    bl_c = set.union(*(blacklist.get(k, set()) for k in ("convert", "build", "diff"))) | bl
    todo = [t for t in active if t not in bl_c]

    # Check for cached Fortran output .txt — skip Fortran build if cache
    # exists and is newer than all source .f/.f90 files for the test.
    def _find_newest_source(test_name: str):
        """Return mtime of the newest Fortran source file for a test, or None."""
        src = _find_source(test_name)
        return src.stat().st_mtime if src else None

    cached_tests = set()
    build_fort = []
    stale_removed = 0
    for t in todo:
        if is_convert_only(t):
            continue  # no Fortran executable — structural CHECK test only
        txt = _txt_path(t, fc_short, int8_suffix)
        if txt.is_file():
            src_mtime = _find_newest_source(t)
            if src_mtime is not None and txt.stat().st_mtime < src_mtime:
                txt.unlink()
                stale_removed += 1
                build_fort.append(t)
            else:
                cached_tests.add(t)
        else:
            build_fort.append(t)
    if stale_removed:
        print(f"{ts()} {yellow(f'Stale cache removed: {stale_removed} file(s)')}")

    targets = (
        [f"f2c_{t}_{fc_short}" for t in build_fort] +
        [f"f2c_{t}_cpp" for t in todo if not is_convert_only(t)] +
        [f"f2c_{t}_convert" for t in todo if is_convert_only(t)]
    )
    print(f"fort cached={len(cached_tests)}, need_build={len(set(todo) - cached_tests)}")

    # ── Compute blacklisted targets ────────────────────────────
    other_skip = set(active) - set(todo)

    if args.dry_run:
        n_build = len(targets)
        n_total = len(selected)
        n_skip_total = n_total - n_build
        print(f"  Tests:     {n_total}")
        print(f"  Build:     {n_build}")
        print(f"  Skip:      {n_skip_total}")
        print(f"  Targets:   {len(selected)} active, {len(skipped)} blacklisted")
        return 0

    # ── Report skipped (with sequence numbers) ─────────────────
    all_skipped = list(skipped) + list(other_skip)
    n_skip = len(all_skipped)
    w_skip = len(str(n_skip)) if n_skip else 1
    for i, t in enumerate(all_skipped, 1):
        print(f"{ts()} [{i:>{w_skip}}/{n_skip}] {yellow('SKIP')} {t}", flush=True)

    if not targets:
        print(f"{ts()} {yellow('No targets to build')}")
        return 0

    # ── Build targets (single batch, progress from cmake_build.log) ──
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
        else:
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
        elif lp == "f2c":
            # convert-only test: artifact is the generated .cpp.  A multi-file
            # convert (e.g. gap_a82int → main.cpp + na12if.cpp) has no
            # <name>.cpp, so accept any .cpp in the gen dir.
            _gd = BUILD_DIR / "gen" / name
            art = next(_gd.glob("*.cpp"), None) if _gd.is_dir() else None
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
            if t.endswith("_convert") and is_convert_only(name):
                # convert-only test: artifact is the generated .cpp.  A
                # multi-file convert (gap_a82int → main.cpp + na12if.cpp) has
                # no <name>.cpp, so accept any .cpp in the gen dir.
                _gd = BUILD_DIR / "gen" / name
                art = next(_gd.glob("*.cpp"), None) if _gd.is_dir() else None
                if art and art.exists():
                    ok_list.append(t)
                else:
                    fail_list.append(t)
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
    fort_built = {t.removeprefix("f2c_").removesuffix(f"_{fc_short}") for t in ok_list
                  if t.endswith(f"_{fc_short}")}
    fort_built |= cached_tests
    cpp_built = {t.removeprefix("f2c_").removesuffix("_cpp") for t in ok_list
                 if t.endswith("_cpp")}
    test_names = sorted((fort_built & cpp_built) |
                        {t for t in todo if is_convert_only(t)})
    build_time = time.time() - t0 - cfg_time

    # ── Run Fortran executables and save cached output ─────────
    passed = []
    diffs = []
    saved = 0
    for t in test_names:
        cache_path = _txt_path(t, fc_short, int8_suffix)
        if cache_path.exists():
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
            except Exception as e:
                print(f"  {red(f'FAIL {t}: {e}')}")
    if saved:
        print(f"  {yellow(f'Cached {saved} Fortran output file(s) for future runs')}", end="", flush=True)
        print()

    if test_names:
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
            if is_pass:
                passed.append(name)
            elif is_diff:
                diffs.append(name)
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
    if test_names:
        print(f"{ts()} {'CTest':<20} {ctest_time:>8.1f}s")
    print(f"{ts()} {'─' * 28}")
    print(f"{ts()} {green(bold('Total')):<20} {green(bold(f'{total_time:.1f}s')):>8}")
    print(f"{ts()} {'─' * 42}")

    # ── Summary ────────────────────────────────────────────────
    # Three categories: Test (run-and-diff), Convert (convert-only),
    # Unit (pytest).  Total = sum of the three.
    sep_s = "-" * 55

    ct_ran = 'ct_pass' in dir()
    passed_set = set(passed) if ct_ran else set()
    diff_set = set(diffs) if ct_ran else set()

    conv_names = {n for n in test_names if is_convert_only(n)}
    rd_names = set(test_names) - conv_names

    # Build failures by category (target-level target → test name)
    rd_build_fail = set()
    conv_build_fail = set()
    for t in fail_list:
        lp, name = _target_label(t, fc_short)
        if lp == "f2c":
            conv_build_fail.add(name)
        else:
            rd_build_fail.add(name)

    # ctest results split by category.  A convert-only test that failed to
    # build also fails its ctest (f2c_check finds no .cpp) — union to avoid
    # double-counting.
    rd_pass = len(passed_set & rd_names)
    rd_diff = len(diff_set & rd_names)
    rd_fail = len(rd_build_fail)
    conv_pass = len(passed_set & conv_names)
    conv_fail = len((diff_set & conv_names) | conv_build_fail)

    all_skip = list(skipped) + list(other_skip)
    rd_skip = sum(1 for n in all_skip if n not in conv_names)
    conv_skip = sum(1 for n in all_skip if n in conv_names)

    unit_passed, unit_failed = unit

    rd_total = rd_pass + rd_diff + rd_fail + rd_skip
    conv_total = conv_pass + conv_fail + conv_skip
    unit_total = unit_passed + unit_failed

    t_pass = rd_pass + conv_pass + unit_passed
    t_diff = rd_diff
    t_fail = rd_fail + conv_fail + unit_failed
    t_skip = rd_skip + conv_skip
    t_total = rd_total + conv_total + unit_total

    def _row(label, total, npass, ndiff, nfail, nskip):
        diff_c = red(f'{ndiff:>8}') if ndiff else f'{ndiff:>8}'
        fail_c = red(f'{nfail:>8}') if nfail else f'{nfail:>8}'
        skip_c = yellow(f'{nskip:>8}') if nskip else f'{nskip:>8}'
        return (f"{ts()} {label:<8} {total:>8} {green(f'{npass:>8}')} "
                f"{diff_c} {fail_c} {skip_c}")

    print(f"\n{ts()} {bold(sep_s)}")
    print(f"{ts()} {bold('Results'.center(52))}")
    print(f"{ts()} {bold(sep_s)}")
    hdr = f"{'':<8} {'Total':>8} {'PASS':>8} {'DIFF':>8} {'FAIL':>8} {'Skip':>8}"
    print(f"{ts()} {hdr}")
    print(f"{ts()} {'-'*8} {'-'*8} {'-'*8} {'-'*8} {'-'*8} {'-'*8}")
    print(_row('Test', rd_total, rd_pass, rd_diff, rd_fail, rd_skip))
    print(_row('Convert', conv_total, conv_pass, 0, conv_fail, conv_skip))
    print(_row('Unit', unit_total, unit_passed, 0, unit_failed, 0))
    print(f"{ts()} {bold(sep_s)}")
    print(_row('Total', t_total, t_pass, t_diff, t_fail, t_skip))
    print(f"{ts()} {bold(sep_s)}")

    has_diff = bool(diff_set)
    if fail_list or has_diff:
        return 1
    return 0


if __name__ == "__main__":
    main()
