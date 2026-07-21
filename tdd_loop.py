#!/usr/bin/env python3
"""
DeepF2C 迭代修复循环

每次迭代:
  1. 运行回归测试: pypy3 run.py --real8 -j8  (优先 pypy3，回退 python3)
  2. 如果回归测试全部通过（退出码 0）→ 跳出循环，成功结束
  3. 如果存在失败案例（退出码非 0）→ 调用 copilot -p 修复
  4. 等待后回到步骤 1

用法:
  python3 tdd_loop.py
  python3 tdd_loop.py --wait 10        # copilot 结束后等待秒数
  python3 tdd_loop.py --max-iter 20    # 最大迭代次数
  python3 tdd_loop.py --int8           # 8-byte 模式
  python3 tdd_loop.py --fc gfortran    # 指定 Fortran 编译器
"""

import subprocess, sys, time, argparse, os, shutil, json, re
from typing import Optional
from datetime import datetime
from pathlib import Path
from agent_runner import run_agent

# ── Tee: duplicate stdout/stderr to a log file ────────────────
class _Tee:
    """Duplicate writes to both the original stream and a log file."""
    def __init__(self, stream, log_file):
        self.stream = stream
        self.log_file = log_file
    def write(self, text):
        self.stream.write(text)
        self.log_file.write(text)
        self.log_file.flush()
    def flush(self):
        self.stream.flush()
        self.log_file.flush()

FINISHED_FLAG = "finished.txt"
DEFAULT_WAIT = 1
DEFAULT_MAX_ITER = 100
# Python 解释器：优先 pypy3，回退到当前解释器
PYTHON_RUNNER = shutil.which("pypy3") or sys.executable
# copilot 环境变量
# ── Agent environment auto-loaded from .vscode/agent.json by agent_runner ──
_here = Path(__file__).resolve().parent
_PJ = json.loads((_here / 'prompt.json').read_text())

# ── Default paths for todo.md generation ──
PROJECT_ROOT = _here
DEFAULT_CTEST_LOG = PROJECT_ROOT / "build_test" / "ctest_output.log"
DEFAULT_BUILD_LOG = PROJECT_ROOT / "build_test" / "cmake_build.log"
DEFAULT_TODO = PROJECT_ROOT / "todo.md"


# ═══════════════════════════════════════════════════════════════
# todo.md 生成（原 upd_todo.py 功能）
# ═══════════════════════════════════════════════════════════════

def parse_ctest_output(log_path: Path) -> dict[str, str]:
    """Extract test comparison results from ctest_output.log.

    Returns {name: status} where status is one of:
      "pass" - output matches Fortran reference
      "diff" - output mismatch
    """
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


def parse_build_status(build_log_path: Path, build_system: str = "ninja") -> dict[str, str]:
    """Extract build results from cmake_build.log.

    Returns {name: status} where status is one of:
      "pass"       - all targets built successfully
      "fail_cpp"   - C++ compilation failed
      "fail_f2c"   - f2c pipeline (Fortran→C++ conversion) failed

    Supports ninja (default) and make log formats.
    """
    if not build_log_path.is_file():
        return {}
    text = build_log_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    if build_system == "make":
        return _parse_build_status_make(lines)
    else:
        return _parse_build_status_ninja(lines)


def _parse_build_status_ninja(lines: list[str]) -> dict[str, str]:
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
    for line in lines:
        if line.startswith("FAILED:"):
            remainder = line[len("FAILED:"):].strip()
            first_path = remainder.split()[0] if remainder else ""
            m = re.search(r"(?:^|/)gen/(\w+)/(\w+)(\.cpp(?:\.o)?)", first_path)
            if m:
                name = m.group(1)
                suffix = m.group(3)
                if suffix == ".cpp":
                    fail_f2c.add(name)
                else:
                    fail_cpp.add(name)
                continue
            m = re.search(r"\bf2c_(\w+)_cpp\b", first_path)
            if m:
                fail_cpp.add(m.group(1))
                continue
            if "/" in first_path:
                dir_name = first_path.split("/")[0]
                if dir_name in all_targets:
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


def _parse_build_status_make(lines: list[str]) -> dict[str, str]:
    built: set[str] = set()
    for line in lines:
        m = re.search(r"Built target f2c_(\w+)_cpp", line)
        if m:
            built.add(m.group(1))
    failed: set[str] = set()
    for line in lines:
        if "error:" in line:
            m = re.search(r"/gen/(\w+)/", line)
            if m:
                name = m.group(1)
                if name not in built:
                    failed.add(name)
    results: dict[str, str] = {}
    for name in built:
        results[name] = "pass"
    for name in failed:
        results[name] = "fail"
    return results


def merge_results(build_results: dict[str, str],
                  test_results: dict[str, str]) -> dict[str, str]:
    merged: dict[str, str] = {}
    for name, status in build_results.items():
        merged[name] = status
    for name, status in test_results.items():
        if status == "diff":
            merged[name] = "diff"
        elif status == "pass" and name not in merged:
            merged[name] = "pass"
    return merged


# ═══════════════════════════════════════════════════════════════
# 多配置聚合: 扫描所有 build_test* 目录
# ═══════════════════════════════════════════════════════════════

def _build_dir_config(bd: Path) -> str:
    """Extract config string like 'i4_ifort' from a build_test* dir name."""
    name = bd.name
    if name.startswith('build_test_'):
        return name[len('build_test_'):]
    return name


def _aggregate_all() -> dict:
    """Scan all build_test* dirs and aggregate per-stem results with per-config info.

    Returns {stem: {"build": {config: status}, "test": {config: status}}}
    """
    agg: dict = {}
    for bd in sorted(PROJECT_ROOT.glob('build_test*')):
        if not bd.is_dir():
            continue
        config = _build_dir_config(bd)
        build_res = parse_build_status(bd / 'cmake_build.log')
        test_res = parse_ctest_output(bd / 'ctest_output.log')
        for stem, status in build_res.items():
            agg.setdefault(stem, {}).setdefault('build', {})[config] = status
        for stem, status in test_res.items():
            agg.setdefault(stem, {}).setdefault('test', {})[config] = status
    return agg


def _agg_worst_status(entry: dict) -> str:
    """Determine worst status across all configs (fail_f2c > fail_cpp > diff > pass)."""
    for cfg, st in entry.get('build', {}).items():
        if st == 'fail_f2c':
            return 'fail_f2c'
    for cfg, st in entry.get('build', {}).items():
        if st == 'fail_cpp':
            return 'fail_cpp'
    for cfg, st in entry.get('test', {}).items():
        if st == 'diff':
            return 'diff'
    return 'pass'


def _agg_failing_configs(entry: dict, status: str) -> list[str]:
    """Return sorted list of configs where build/test equals status."""
    cfgs: set[str] = set()
    for cfg, st in entry.get('build', {}).items():
        if st == status:
            cfgs.add(cfg)
    for cfg, st in entry.get('test', {}).items():
        if st == status:
            cfgs.add(cfg)
    return sorted(cfgs)


def _agg_passing_configs(entry: dict) -> list[str]:
    """Return sorted list of configs where the test passed."""
    cfgs: set[str] = set()
    for cfg, st in entry.get('test', {}).items():
        if st == 'pass':
            cfgs.add(cfg)
    for cfg, st in entry.get('build', {}).items():
        if st == 'pass' and cfg not in entry.get('test', {}):
            cfgs.add(cfg)
    return sorted(cfgs)


def build_todo_aggregated(agg: dict) -> str:
    """Generate todo.md content from multi-config aggregated data.

    Each [ ] entry includes the failing configs (e.g. 'i4_ifort, i8_ifort').
    """
    # Categorize stems by worst status
    fail_f2c_stems: dict[str, list[str]] = {}
    fail_cpp_stems: dict[str, list[str]] = {}
    diff_stems: dict[str, list[str]] = {}
    pass_stems: set[str] = set()

    for stem, entry in agg.items():
        ws = _agg_worst_status(entry)
        if ws == 'fail_f2c':
            fail_f2c_stems[stem] = _agg_failing_configs(entry, 'fail_f2c')
        elif ws == 'fail_cpp':
            fail_cpp_stems[stem] = _agg_failing_configs(entry, 'fail_cpp')
        elif ws == 'diff':
            diff_stems[stem] = _agg_failing_configs(entry, 'diff')
        else:
            pass_stems.add(stem)

    total = len(agg)
    lines = []
    lines.append("# DeepF2C 待办列表\n\n")
    lines.append("> 自动生成: `python3 tdd_loop.py --update-only`\n")
    configs = sorted(set(
        _build_dir_config(bd) for bd in PROJECT_ROOT.glob('build_test*') if bd.is_dir()
    ))
    lines.append(f"> 来源配置: {', '.join(configs)}\n\n")
    lines.append("**状态标记**: ` - [ ]` 待修复 | `[x]` 已完成\n\n")
    lines.append("## 统计\n\n")
    lines.append("| 状态 | 数量 |\n")
    lines.append("|------|------|\n")
    lines.append(f"| ❌ 编译失败 FAIL(f2c) | {len(fail_f2c_stems)} |\n")
    lines.append(f"| ❌ 编译失败 FAIL(CPP) | {len(fail_cpp_stems)} |\n")
    lines.append(f"| ⚠ 输出不一致 (DIFF) | {len(diff_stems)} |\n")
    lines.append(f"| ✅ 通过 (PASS) | {len(pass_stems)} |\n")
    lines.append(f"| **总计** | **{total}** |\n\n")

    lines.append("### ❌ 编译失败 FAIL(f2c)\n\n")
    lines.append("> Fortran→C++ 转换错误\n\n")
    if fail_f2c_stems:
        for t in sorted(fail_f2c_stems):
            cfg_str = ', '.join(fail_f2c_stems[t])
            lines.append(f" - [ ] {t} [f2c: {cfg_str}] (测试案例 f2c 失败)\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")

    lines.append("### ❌ 编译失败 FAIL(CPP)\n\n")
    lines.append("> C++ 编译错误\n\n")
    if fail_cpp_stems:
        for t in sorted(fail_cpp_stems):
            cfg_str = ', '.join(fail_cpp_stems[t])
            lines.append(f" - [ ] {t} [build: {cfg_str}] (测试案例 BUILD 失败)\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")

    lines.append("### ⚠ 输出不一致 (DIFF)\n\n")
    lines.append("> C++ 输出与 Fortran 基准对比不一致\n\n")
    if diff_stems:
        for t in sorted(diff_stems):
            cfg_str = ', '.join(diff_stems[t])
            # Also show which configs PASS for context
            pass_cfgs = _agg_passing_configs(agg[t])
            extra = ''
            if pass_cfgs:
                extra = f' ✅ {", ".join(pass_cfgs)}'
            lines.append(f" - [ ] {t} [DIFF: {cfg_str}{extra}] (测试案例 DIFF 失败)\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")
    return "".join(lines)


def build_todo(results: dict[str, str]) -> str:
    """Generate todo.md content."""
    pass_set = {n for n, s in results.items() if s == "pass"}
    fail_cpp_set = {n for n, s in results.items() if s == "fail_cpp"}
    fail_f2c_set = {n for n, s in results.items() if s == "fail_f2c"}
    diff_set = {n for n, s in results.items() if s == "diff"}
    total = len(results)
    lines = []
    lines.append("# DeepF2C 待办列表\n\n")
    lines.append("> 自动生成: `python3 tdd_loop.py --update-only` (优先使用 `pypy3`)\n")
    lines.append("> 来源: `build_test/ctest_output.log` + `build_test/cmake_build.log`\n\n")
    lines.append("**状态标记**: ` - [ ]` 待修复 | `[x]` 已完成\n\n")
    lines.append("## 统计\n\n")
    lines.append("| 状态 | 数量 |\n")
    lines.append("|------|------|\n")
    lines.append(f"| ❌ 编译失败 FAIL(f2c) | {len(fail_f2c_set)} |\n")
    lines.append(f"| ❌ 编译失败 FAIL(CPP) | {len(fail_cpp_set)} |\n")
    lines.append(f"| ⚠ 输出不一致 (DIFF) | {len(diff_set)} |\n")
    lines.append(f"| ✅ 通过 (PASS) | {len(pass_set)} |\n")
    lines.append(f"| **总计** | **{total}** |\n\n")
    lines.append("### ❌ 编译失败 FAIL(f2c)\n\n")
    lines.append("> Fortran→C++ 转换错误\n\n")
    if fail_f2c_set:
        for t in sorted(fail_f2c_set):
            lines.append(f" - [ ] {t} (测试案例 f2c 失败)\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")
    lines.append("### ❌ 编译失败 FAIL(CPP)\n\n")
    lines.append("> C++ 编译错误\n\n")
    if fail_cpp_set:
        for t in sorted(fail_cpp_set):
            lines.append(f" - [ ] {t} (测试案例 BUILD 失败)\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")
    lines.append("### ⚠ 输出不一致 (DIFF)\n\n")
    lines.append("> C++ 输出与 Fortran 基准对比不一致\n\n")
    if diff_set:
        for t in sorted(diff_set):
            lines.append(f" - [ ] {t} (测试案例 DIFF 失败)\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")
    return "".join(lines)


def update_todo(ctest_log: Path = DEFAULT_CTEST_LOG,
                build_log: Path = DEFAULT_BUILD_LOG,
                build_system: str = "ninja",
                output: Path = DEFAULT_TODO) -> int:
    """Regenerate todo.md from build logs. Returns 0 on success."""
    test_results = parse_ctest_output(ctest_log)
    build_results = parse_build_status(build_log, build_system)
    results = merge_results(build_results, test_results)
    if not results:
        print(f"ERROR: No test or build results found.")
        print(f"  Checked ctest log: {ctest_log}")
        print(f"  Checked build log: {build_log}")
        return 1
    content = build_todo(results)
    # Preserve everything from "### 其他需求" onwards (user-maintained section)
    if output.is_file():
        existing = output.read_text(encoding="utf-8")
        m = re.search(r"^### .+需求", existing, re.MULTILINE)
        if m:
            tail = existing[m.start():]
            content += tail + "\n"
    with open(output, "w", encoding="utf-8") as f:
        f.write(content)
    n_pass = sum(1 for s in results.values() if s == "pass")
    n_fail_cpp = sum(1 for s in results.values() if s == "fail_cpp")
    n_fail_f2c = sum(1 for s in results.values() if s == "fail_f2c")
    n_diff = sum(1 for s in results.values() if s == "diff")
    print(f"{output} generated")
    print(f"  Sources: {ctest_log}, {build_log}")
    print(f"  FAIL(CPP): {n_fail_cpp}")
    print(f"  FAIL(f2c): {n_fail_f2c}")
    print(f"  DIFF: {n_diff}")
    print(f"  PASS: {n_pass}")
    return 0


def gen_prompt(first_todo) -> str:
    prompt_json = json.loads((Path("prompt.json")).read_text())
    base = "\n".join(prompt_json["tests"]).format(first_todo=first_todo)
    # If the entry contains config info in brackets, extract it for the prompt
    # e.g. "gap_xxx [DIFF: i4_ifort] (测试案例 DIFF 失败)"
    m = re.search(r'\[([^\]]+)\]', first_todo)
    if m:
        base += f"\n\n**配置信息**: {m.group(1)} — agent 需确保修复对指定编译配置生效。"
    return base


def ts() -> str:
    return datetime.now().strftime("%H:%M:%S")

def find_first_todo(todo_path: str = "todo.md") -> Optional[list]:
    """Return unchecked checkbox items (multi-line supported) from todo.md.
    Each item is a (line_index, text) tuple where line_index is the first
    line of the checkbox and text is the full joined text.

    Rules:
    - Blank lines inside an item are skipped (not a break).
    - Lines starting with "#" (section headers) end the continuation.
    - Nested checkboxes (more indented) are included as part of the parent.
    - Same/outer-level checkboxes start a new todo."""
    try:
        with open(todo_path) as f:
            lines = f.readlines()
        todos = []
        i = 0
        while i < len(lines):
            line = lines[i]
            stripped = line.strip()
            if stripped.startswith("- [ ]") or stripped.startswith("[ ]"):
                start = i
                base_indent = len(line) - len(line.lstrip())
                parts = [stripped]
                i += 1
                while i < len(lines):
                    raw = lines[i]
                    s = raw.strip()
                    if not s:
                        i += 1
                        continue  # skip blank lines inside an item
                    if s.startswith("#"):
                        break  # section header → end continuation
                    indent = len(raw) - len(raw.lstrip())
                    if s.startswith("- [") or s.startswith("["):
                        if indent > base_indent:
                            # Nested checkbox → include in parent text
                            parts.append(s)
                            i += 1
                            continue
                        else:
                            # Same/outer level → new todo starts here
                            break
                    # Non-checkbox line → continuation
                    parts.append(s)
                    i += 1
                todos.append((start, " ".join(parts)))
            else:
                i += 1
        return todos
    except FileNotFoundError:
        return None


def main():
    ap = argparse.ArgumentParser(description="DeepF2C 迭代修复循环")
    ap.add_argument("--wait", type=int, default=DEFAULT_WAIT,
                    help="copilot 结束后等待秒数 (默认: 10)")
    ap.add_argument("--agent", default="copilot",
                    choices=("copilot", "codex", "claude"),
                    help='后端 agent: copilot、codex 或 claude (默认: copilot)')
    ap.add_argument("--update", action="store_true",
                    help="每次迭代后自动更新 todo.md")
    ap.add_argument("--update-only", action="store_true",
                    help="仅从日志重新生成 todo.md 后退出")
    ap.add_argument("--ctest-log", type=Path, default=DEFAULT_CTEST_LOG,
                    help="ctest_output.log 路径 (默认: build_test/ctest_output.log)")
    ap.add_argument("--build-log", type=Path, default=DEFAULT_BUILD_LOG,
                    help="cmake_build.log 路径 (默认: build_test/cmake_build.log)")
    ap.add_argument("--build-system", choices=("ninja", "make"), default="ninja",
                    help="构建系统格式 (默认: ninja)")
    ap.add_argument("--output", "-o", type=Path, default=DEFAULT_TODO,
                    help="todo.md 输出路径 (默认: todo.md)")
    ap.add_argument("--int8", "-i8", action="store_true",
                    help="8-byte INTEGER & REAL 模式 (对应 build_test_i8_*)")
    ap.add_argument("--fc", default="ifort",
                    help="Fortran 编译器 (默认: ifort)")
    args = ap.parse_args()

    # ── 用于单配置回归测试的构建目录（循环内使用） ──
    int8_suffix = "_i8" if args.int8 else "_i4"
    fc_short = Path(args.fc).stem
    build_dir = PROJECT_ROOT / f"build_test{int8_suffix}_{fc_short}"
    ctest_log = build_dir / "ctest_output.log"
    build_log = build_dir / "cmake_build.log"
    args.ctest_log = args.ctest_log if args.ctest_log != DEFAULT_CTEST_LOG else ctest_log
    args.build_log = args.build_log if args.build_log != DEFAULT_BUILD_LOG else build_log

    # ── 多配置汇总: 扫描所有 build_test* 目录 ──
    def _regenerate_todo_all():
        """Aggregate results from all build_test* dirs into todo.md."""
        agg = _aggregate_all()
        if not agg:
            print("ERROR: No build_test* directories found with results.")
            return
        content = build_todo_aggregated(agg)
        if args.output.is_file():
            existing = args.output.read_text(encoding="utf-8")
            m = re.search(r"^### .+需求", existing, re.MULTILINE)
            if m:
                content += existing[m.start():] + "\n"
        args.output.write_text(content, encoding="utf-8")
        n_pass = sum(1 for e in agg.values() if _agg_worst_status(e) == 'pass')
        n_fail = sum(1 for e in agg.values() if _agg_worst_status(e) != 'pass')
        print(f"{args.output} generated (scan all build_test* dirs)")
        print(f"  FAIL: {n_fail}, PASS: {n_pass}")

    # ── --update-only: 仅重新生成 todo.md 后退出 ──
    if args.update_only:
        _regenerate_todo_all()
        sys.exit(0)

    # ── --update: 一开始先更新一次 todo.md ──
    if args.update:
        print(f"[{ts()}] 重新生成 todo.md ...")
        _regenerate_todo_all()

    all_pass = False
    iteration = 1
    while True:
        print(f"\n{'='*60}")
        print(f"[{ts()}] TDD Loop {iteration}")
        iteration += 1
        print(f"{'='*60}")

        # 解析 todo.md，如果没有待修复项则退出
        todos = find_first_todo()
        if not todos:
            print(f"[{ts()}] ✅ todo.md 中已无待修复项，任务完成")
            all_pass = True
            break
        test_line_idx, test_name = todos[0]
        print(f"[{ts()}] 剩余需求数量:{len(todos)}，当前处理: {test_name}")

        # Snapshot HEAD before agent runs (detect if agent commits)
        head_before = subprocess.run(
            ['git', 'rev-parse', 'HEAD'], capture_output=True, text=True,
            cwd=PROJECT_ROOT).stdout.strip()

        # 调用 agent（实时输出到终端）
        prompt = gen_prompt(test_name)
        print(f"[{ts()}] 调用 agent: {args.agent}")
        run_agent(prompt, agent=args.agent, continue_session = True)

        # Revert if agent committed
        head_after = subprocess.run(
            ['git', 'rev-parse', 'HEAD'], capture_output=True, text=True,
            cwd=PROJECT_ROOT).stdout.strip()
        if head_before != head_after:
            print(f"[{ts()}] Agent committed — reverting (keeping file changes) ...")
            subprocess.run(['git', 'reset', '--soft', head_before],
                           cwd=PROJECT_ROOT, capture_output=True)

        # ── Code review: check modified files for anti-patterns ──
        modified = subprocess.run(
            ['git', 'diff', '--name-only', '--', 'src/', 'tests/'],
            capture_output=True, text=True, cwd=PROJECT_ROOT).stdout.strip()
        added = subprocess.run(
            ['git', 'diff', '--name-only', '--diff-filter=A', '--', 'src/', 'tests/'],
            capture_output=True, text=True, cwd=PROJECT_ROOT).stdout.strip()
        if modified or added:
            changed_files = (modified + '\n' + added).strip().splitlines()
            changed_files = sorted(set(f for f in changed_files if f.strip()))
            print(f"[{ts()}] 📝 Code review on {len(changed_files)} changed file(s) ...")
            review_prompt = (
                "code review\n\n"
                "请严格审查以下对 deepf2c 的修改，检查是否有违反泛化原则的问题：\n"
                "1. 禁止硬编码特定变量名/路径/数值\n"
                "2. 禁止单场景分支无抽象\n"
                "3. 禁止调试/临时代码\n"
                "4. 禁止异常吞噬\n"
                "5. 禁止魔法数字\n\n"
                f"修改的文件：\n" + "\n".join(f"- {f}" for f in changed_files) + "\n\n"
                "逐文件审查，输出严重等级。"
            )
            run_agent(review_prompt, agent=args.agent)

        # 更新 todo.md：案例类需验证通过才打勾，非案例类直接打勾
        def _check_todo(line_idx: int, full_text: str) -> None:
            """Mark checkbox (and its nested children) as done by line index."""
            todo_path = "todo.md"
            try:
                with open(todo_path) as f:
                    lines = f.readlines()
                if line_idx < len(lines):
                    base_indent = len(lines[line_idx]) - len(lines[line_idx].lstrip())
                    # Mark parent
                    lines[line_idx] = lines[line_idx].replace("[ ]", "[x]", 1)
                    # Mark nested child checkboxes
                    j = line_idx + 1
                    while j < len(lines):
                        raw = lines[j]
                        s = raw.strip()
                        if not s:
                            j += 1
                            continue
                        indent = len(raw) - len(raw.lstrip())
                        if indent <= base_indent:
                            break
                        if s.startswith("- [ ]") or s.startswith("[ ]"):
                            lines[j] = lines[j].replace("[ ]", "[x]", 1)
                        j += 1
                    with open(todo_path, "w") as f:
                        f.writelines(lines)
                    print(f"[{ts()}] ✅ 已打勾: {full_text[:60]}...")
            except Exception as e:
                print(f"[{ts()}] ⚠ 更新 todo.md 失败: {e}")

        if "(测试案例 " not in test_name:
            print(f"[{ts()}] 非案例 todo，直接打勾: {test_name}")
            _check_todo(test_line_idx, test_name)

        # 跑回归测试，验证 agent 修复是否通过
        print(f"[{ts()}] 运行回归测试 ...")
        cmd = [PYTHON_RUNNER, "run.py"]
        if args.int8:
            cmd.append("--int8")
        if args.fc != "ifort":
            cmd.extend(["--fc", args.fc])
        rc_test = subprocess.run(cmd, cwd=PROJECT_ROOT).returncode
        # 重新生成 todo.md，汇总所有配置的测试状态
        _regenerate_todo_all()

        # 如果修复了测试案例，回归通过后由脚本统一提交
        if rc_test == 0 and "(测试案例 " in test_name:
            # Extract test name from todo line, e.g. "gap_com12 (测试案例 BUILD 失败)"
            # Strip checkbox prefix ("- [ ]" or "[ ]") from test_name
            cleaned = test_name
            if cleaned.startswith("- [ ]"):
                cleaned = cleaned[5:]
            elif cleaned.startswith("[ ]"):
                cleaned = cleaned[3:]
            test_stem = cleaned.split()[0].split("(")[0].strip()
            # Check both staged and unstaged changes in src/
            staged = subprocess.run(
                ['git', 'diff', '--cached', '--name-only', '--', 'src/'],
                capture_output=True, text=True, cwd=PROJECT_ROOT).stdout.strip()
            unstaged = subprocess.run(
                ['git', 'diff', '--name-only', '--', 'src/'],
                capture_output=True, text=True, cwd=PROJECT_ROOT).stdout.strip()
            src_changed = bool(staged or unstaged)
            if src_changed:
                commit_msg = f"fix: {test_stem}"
                subprocess.run(['git', 'add', 'src/'], cwd=PROJECT_ROOT, check=False)
                cr = subprocess.run(['git', 'commit', '-m', commit_msg],
                                    cwd=PROJECT_ROOT, capture_output=True, text=True)
                if cr.returncode == 0:
                    print(f"[{ts()}] ✅ Committed: {commit_msg}")
                else:
                    print(f"[{ts()}] ⚠ git commit: {(cr.stdout+cr.stderr)[-200:]}")
            else:
                print(f"[{ts()}] ⚠ No src/ changes to commit")

        print(f"[{ts()}] ⏳ 等待 {args.wait} 秒后开始下一轮 ...")
        time.sleep(args.wait)

    if all_pass:
        print(f"\n[{ts()}] 🎉 全部测试通过！任务完成")
        sys.exit(0)
    else:
        print(f"\n[{ts()}] ❌ 尚未全部通过")
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(f"\n[{ts()}] ⚠ 用户中断")
        sys.exit(0)
