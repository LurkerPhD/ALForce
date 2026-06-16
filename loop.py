#!/usr/bin/env python3
"""
DeepF2C 迭代修复循环

每次迭代:
  1. 如果根目录存在 finished.txt → 退出（任务完成）
  2. 删除 finished.txt（防止残留干扰）
  3. 调用 copilot -p 执行修复指令
  4. 如果 copilot 执行过程中根目录出现了 finished.txt → 退出
  5. 等待后回到步骤 1

用法:
  python3 loop.py
  python3 loop.py --wait 10        # copilot 结束后等待秒数
  python3 loop.py --max-iter 20    # 最大迭代次数
"""

import subprocess, sys, time, argparse, os
from datetime import datetime
from pathlib import Path

FINISHED_FLAG = "finished.txt"
DEFAULT_WAIT = 10
DEFAULT_MAX_ITER = 100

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

PROMPT = (
    "根据 build_test/cmake_build.log 和 test_run.log 来判断失败的案例，"
    "如果全部案例成功PASS，则在根目录新建文件 finished.txt，否则修复案例问题。"
    "本次修复完后进行一次提交，提交信息用英文写。"
)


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


def main():
    ap = argparse.ArgumentParser(description="DeepF2C 迭代修复循环")
    ap.add_argument("--wait", type=int, default=DEFAULT_WAIT,
                    help="copilot 结束后等待秒数 (默认: 10)")
    ap.add_argument("--max-iter", type=int, default=DEFAULT_MAX_ITER,
                    help="最大迭代次数 (默认: 100)")
    args = ap.parse_args()

    for iteration in range(1, args.max_iter + 1):
        print(f"\n{'='*60}")
        print(f"[{ts()}] 迭代 {iteration}/{args.max_iter}")
        print(f"{'='*60}")

        # 检查 finished.txt
        if Path(FINISHED_FLAG).exists():
            print(f"[{ts()}] ✅ 检测到 {FINISHED_FLAG}，所有案例通过！")
            sys.exit(0)

        # 调用 copilot（实时输出到终端）
        cmd = ["copilot", "-p", PROMPT, "--allow-all-tools", "--resume"]
        print(f"[{ts()}] 调用 {' '.join(cmd)}")
        run_command(cmd)

        # copilot 执行过程中可能已创建 finished.txt
        if Path(FINISHED_FLAG).exists():
            print(f"[{ts()}] ✅ copilot 执行期间创建了 {FINISHED_FLAG}，所有案例通过！")
            sys.exit(0)

        if rc != 0:
            print(f"[{ts()}] ⚠ copilot 退出码 {rc}，继续下一轮")

        if iteration < args.max_iter:
            print(f"[{ts()}] ⏳ 等待 {args.wait} 秒后开始下一轮 ...")
            time.sleep(args.wait)

    print(f"\n[{ts()}] ❌ 达到最大迭代次数 {args.max_iter}，尚未全部通过")
    sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(f"\n[{ts()}] ⚠ 用户中断")
        sys.exit(0)

