#!/usr/bin/env python3
"""
DeepF2C 迭代修复循环

每次迭代:
  1. 运行全量回归测试: python3 run.py (4 configs: ifort+i4, ifort+i8, gfortran+i4, gfortran+i8)
  2. 全部通过（退出码 0）→ 跳出循环，成功结束
  3. 存在失败案例（退出码非 0）→ 调用 agent 修复
  4. 回到步骤 1

用法:
  python3 tdd_loop.py    # agent 后端由 config.json 的 agent 键配置
"""

import subprocess, sys, time, argparse, os, shutil, json, re
from typing import Optional
from datetime import datetime
from pathlib import Path
if str(Path(__file__).resolve().parent / 'util') not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent / 'util'))
from agent_runner import load_agent_config, run_agent
from git_utils import (
    git_config_user_name, git_head, git_diff_names, git_checkout,
    git_reset_soft,
)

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
_here = Path(__file__).resolve().parent.parent

# ── Default paths for todo.md generation ──
PROJECT_ROOT = _here


def gen_prompt(first_todo, prompt_lines) -> str:
    base = "\n".join(prompt_lines).format(
        first_todo=first_todo)
    # If the entry contains config info in brackets, extract it for the prompt
    # e.g. "gap_xxx [DIFF: i4_ifort] [PASS: i4_gfortran] (测试案例 DIFF 失败)"
    cfgs = re.findall(r'\[([^\]]+)\]', first_todo)
    if cfgs:
        base += f"\n\n**配置信息**: {' | '.join(cfgs)} — agent 需确保修复对指定编译配置生效。"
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
    ap.add_argument("--agent", default=None,
                    help="agent profile 名称（默认: config.json 第一个 profile）")
    args = ap.parse_args()
    me = git_config_user_name(PROJECT_ROOT)

    # Load config once
    cfg = json.loads((Path("config.json")).read_text())
    prompt_lines = cfg["prompt"]["tdd"]
    agent_name = load_agent_config(args.agent)["name"]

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
        # Unit-test items (from pytest failures) may be fixed in tests/ OR src/.
        is_unit_item = "(单元测试失败)" in test_name

        # Snapshot HEAD before agent runs (detect if agent commits)
        head_before = git_head(PROJECT_ROOT)

        # 调用 agent（实时输出到终端）
        prompt = gen_prompt(test_name, prompt_lines)
        print(f"[{ts()}] 调用 agent: {agent_name}")
        run_agent(prompt, agent=args.agent, continue_session = False)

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

        if "(测试案例 " not in test_name and "(单元测试失败)" not in test_name:
            print(f"[{ts()}] 非案例 todo，直接打勾: {test_name}")
            _check_todo(test_line_idx, test_name)

        # 跑回归测试，验证 agent 修复是否通过
        print(f"[{ts()}] 运行回归测试 ...")
        # Extract test stem early (used both for filtering and commit message)
        cleaned = test_name
        if cleaned.startswith("- [ ]"):
            cleaned = cleaned[5:]
        elif cleaned.startswith("[ ]"):
            cleaned = cleaned[3:]
        test_stem = cleaned.split()[0].split("(")[0].strip()
        run_args = [PYTHON_RUNNER, "scripts/run.py"]
        rc_test = subprocess.run(run_args, cwd=PROJECT_ROOT).returncode
        # 如果修复了测试案例，回归通过后由 commit-fix skill 统一提交
        if rc_test == 0 and ("(测试案例 " in test_name or is_unit_item):
            print(f"[{ts()}] 案例 todo，直接打勾: {test_name}")
            _check_todo(test_line_idx, test_name)
            # Unit items commit src/ AND tests/ (the fix is often test-side);
            # case items commit src/ only.
            commit_paths = ['src/', 'tests/'] if is_unit_item else ['src/']
            commit_prompt = '\n'.join(cfg["prompt"]["commit_fix"]).format(
                stem=test_stem, paths=' '.join(commit_paths),
                author=f"{me}/{agent_name}")
            print(f"[{ts()}] 提交修复 (commit-fix skill) ...")
            rc = run_agent(commit_prompt, agent=args.agent, continue_session=False)
            if rc != 0:
                print(f"[{ts()}] ⚠ commit-fix skill 提交失败 (rc={rc}) — 请人工检查")

        print(f"[{ts()}] 继续下一轮 ...")

    if all_pass:
        print(f"\n[{ts()}] 🎉 全部测试通过！任务完成")
        print(f"{'='*80}\n{'='*80}\n\n")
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
