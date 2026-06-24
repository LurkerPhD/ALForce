#!/usr/bin/env python3
"""
DeepF2C 迭代修复循环

每次迭代:
  1. 运行回归测试: pypy3 run.py --real8 --int8 -j8  (优先 pypy3，回退 python3)
  2. 如果回归测试全部通过（退出码 0）→ 跳出循环，成功结束
  3. 如果存在失败案例（退出码非 0）→ 调用 copilot -p 修复
  4. 等待后回到步骤 1

用法:
  python3 loop.py
  python3 loop.py --wait 10        # copilot 结束后等待秒数
  python3 loop.py --max-iter 20    # 最大迭代次数
"""

import subprocess, sys, time, argparse, os, shutil, json
from typing import Optional
from datetime import datetime
from pathlib import Path

FINISHED_FLAG = "finished.txt"
DEFAULT_WAIT = 1
DEFAULT_MAX_ITER = 100
# Python 解释器：优先 pypy3，回退到当前解释器
PYTHON_RUNNER = shutil.which("pypy3") or sys.executable
# copilot 环境变量
COPILOT_ENV = {
    key: val for key, val in {
        "COPILOT_PROVIDER_TYPE": "anthropic",
        "COPILOT_PROVIDER_BASE_URL": "https://api.deepseek.com/anthropic",
        "COPILOT_PROVIDER_API_KEY": "sk-3616ac9fb60c4d05b01a87f164cd43be",
        "COPILOT_MODEL": "deepseek-v4-flash",
        "COPILOT_PROVIDER_MAX_PROMPT_TOKENS": "840000",
        "COPILOT_PROVIDER_MAX_OUTPUT_TOKENS": "128000",
        "COPILOT_OFFLINE": "true",
    }.items()
}


def gen_prompt(first_todo, int8: bool = True) -> str:
    prompt_json = json.loads((Path("prompt.json")).read_text())
    return "\n".join(prompt_json["tests"]).format(first_todo=first_todo) + "\n本次修正全部基于" + ("-i8版本" if int8 else "-i4版本") + "，所有修复不能影响" + ("-i8版本" if not int8 else "-i4版本")


def ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


def run_command(command):
    # 创建子进程
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,  # 合并错误输出
        text=True,  # 以文本模式处理
        bufsize=1,  # 行缓冲
        universal_newlines=True
    )
    
    # 逐行读取并实时打印
    for line in process.stdout:
        print(line, end='')  # 实时打印
        sys.stdout.flush()   # 强制刷新缓冲区
    
    # 等待进程结束
    return process.wait()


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
    ap.add_argument("-i8", "--int8", action="store_true", help="使用 -i8 版本")
    args = ap.parse_args()

    all_pass = False
    iteration = 1
    while True:
        print(f"\n{'='*60}")
        print(f"[{ts()}] 迭代 {iteration}")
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

        # 调用 copilot（实时输出到终端）
        cmd = ["copilot", "-p", gen_prompt(test_name, int8=args.int8), "--allow-all-tools", "--resume"]
        print(f"[{ts()}] 调用 {' '.join(cmd)}")
        run_command(cmd)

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

