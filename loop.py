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

import subprocess, sys, time, argparse, os, shutil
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


def gen_prompt(first_todo):
    return f"处理问题: {first_todo}，处理完后提交，提交信息用英文写。"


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


def find_first_todo(todo_path: str = "todo.md") -> list | None:
    """Return the first unchecked checkbox item from todo.md, or None if all done."""
    try:
        with open(todo_path) as f:
            todos = []
            for line in f:
                if line.strip().startswith("[ ]"):
                    todos.append(line.strip().removeprefix("[ ] ").strip())
            return todos
    except FileNotFoundError:
        return None


def main():
    ap = argparse.ArgumentParser(description="DeepF2C 迭代修复循环")
    ap.add_argument("--wait", type=int, default=DEFAULT_WAIT,
                    help="copilot 结束后等待秒数 (默认: 10)")
    ap.add_argument("--max-iter", type=int, default=DEFAULT_MAX_ITER,
                    help="最大迭代次数 (默认: 100)")
    ap.add_argument("-upd", "--update_todo", action="store_true",
                    help="每次迭代开始时更新 todo.md")
    args = ap.parse_args()

    all_pass = False
    while True:
        print(f"\n{'='*60}")
        print(f"[{ts()}] 迭代 {iteration}/{args.max_iter}")
        print(f"{'='*60}")

        if args.update_todo:
            # 先进行回归测试
            test_cmd = [PYTHON_RUNNER, "run.py", "--real8", "--int8", "-j8"]
            print(f"[{ts()}] 运行回归测试: {' '.join(test_cmd)}")
            test_rc = run_command(test_cmd)
            run_command([PYTHON_RUNNER, "gen_progress.py", "--quiet"])
            print(f"[{ts()}] 形成todo列表") 

        # 解析 todo.md，如果没有待修复项则退出
        todos = find_first_todo()
        if not todos:
            print(f"[{ts()}] ✅ todo.md 中已无待修复项，任务完成")
            all_pass = True
            break
        test_name = todos[0]
        print(f"[{ts()}] 剩余需求数量:{len(todos)}，当前处理: {test_name}")

        # 调用 copilot（实时输出到终端）
        cmd = ["copilot", "-p", gen_prompt(test_name), "--allow-all-tools", "--resume"]
        print(f"[{ts()}] 调用 {' '.join(cmd)}")
        run_command(cmd)

        # 更新 todo.md：案例类需验证通过才打勾，非案例类直接打勾
        def _check_todo(name: str) -> None:
            todo_path = "todo.md"
            try:
                with open(todo_path) as f:
                    content = f.read()
                old_line = f"[ ] {name}"
                new_line = f"[x] {name}"
                content = content.replace(old_line, new_line, 1)
                with open(todo_path, "w") as f:
                    f.write(content)
                print(f"[{ts()}] ✅ 已打勾: {name}")
            except Exception as e:
                print(f"[{ts()}] ⚠ 更新 todo.md 失败: {e}")

        if "案例" in test_name:
            test_name_clean = test_name.split(" ")[0]
            test_cmd = [PYTHON_RUNNER, "run.py", "--real8", "--int8", test_name_clean]
            print(f"[{ts()}] 验证修复: {' '.join(test_cmd)}")
            test_rc = run_command(test_cmd)
            if test_rc == 0:
                print(f"[{ts()}] ✅ {test_name} 测试通过，更新 todo.md")
                _check_todo(test_name)
            else:
                print(f"[{ts()}] ⚠ {test_name} 测试未通过 (退出码 {test_rc})")
        else:
            print(f"[{ts()}] 非案例 todo，直接打勾: {test_name}")
            _check_todo(test_name)

        if iteration < args.max_iter:
            print(f"[{ts()}] ⏳ 等待 {args.wait} 秒后开始下一轮 ...")
            time.sleep(args.wait)

    if all_pass:
        print(f"\n[{ts()}] 🎉 全部测试通过！任务完成")
        sys.exit(0)
    else:
        print(f"\n[{ts()}] ❌ 达到最大迭代次数 {args.max_iter}，尚未全部通过")
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(f"\n[{ts()}] ⚠ 用户中断")
        sys.exit(0)

