#!/usr/bin/env python3
"""
Copilot Task Runner

读取 PROGRESS.md → 找出未处理且非黑名单的案例 → 逐一让 copilot 修复。

用法:
  python3 loop.py                        # 正常执行
  python3 loop.py --dry-run              # 预览模式
  python3 loop.py --wait 10              # 每次任务后等待 10 秒
"""

import subprocess, sys, re, time, argparse, os
from datetime import datetime
from pathlib import Path

# ── 配置 ──────────────────────────────────────────────────────
PROGRESS_FILE = "PROGRESS.md"
PROMPT_FILE   = "prompt.txt"
WAIT_SECONDS  = 5
TEST_DIR      = "test"
# ───────────────────────────────────────────────────────────────


def parse_checkboxes(path: str) -> list[dict]:
    """解析 PROGRESS.md，返回 [{status, text, reason, section, is_blacklist}, ...]。"""
    text = Path(path).read_text(encoding="utf-8")
    tasks = []
    current_section = ""
    for line in text.splitlines():
        # Track section headings
        hm = re.match(r'^###\s+(.+)', line)
        if hm:
            current_section = hm.group(1).strip()
        m = re.match(r'^\s*\[([ xX])\]\s+(.+)', line)
        if not m:
            continue
        status = "done" if m.group(1).lower() == "x" else "pending"
        raw = m.group(2).strip()
        # 提取括号中的失败原因
        reason = ""
        name = raw
        if raw.endswith(")") and "(" in raw:
            idx = raw.rfind("(")
            reason = raw[idx+1:-1].strip()
            name = raw[:idx].strip()
        is_blacklist = "黑名单" in current_section
        tasks.append({
            "status": status, "name": name, "reason": reason,
            "section": current_section, "is_blacklist": is_blacklist,
        })
    return tasks


def find_test_file(name: str) -> str:
    """在 test/ 下查找 .f 或 .f90 文件，返回相对路径或 None。"""
    for ext in (".f", ".f90", ".F", ".F90", ".for", ".f77"):
        p = Path(TEST_DIR) / f"{name}{ext}"
        if p.exists():
            return str(p)
    return None


def build_prompt(template: str, task: dict) -> str:
    """拼装完整的 prompt 字符串。"""
    test_path = find_test_file(task["name"]) or task["name"]
    reason = f" ({task['reason']})" if task["reason"] else ""
    task_line = f"[ ] `{test_path}`{reason}"
    return f"{template}\n\n处理案例: {task_line}"


def main():
    ap = argparse.ArgumentParser(description="Copilot Task Runner")
    ap.add_argument("--dry-run", action="store_true", help="仅预览不执行")
    ap.add_argument("--wait", type=int, default=WAIT_SECONDS, help="任务间隔秒数")
    ap.add_argument("--progress-file", default=PROGRESS_FILE)
    ap.add_argument("--prompt-file",   default=PROMPT_FILE)
    args = ap.parse_args()

    # 1) 读模板
    try:
        template = Path(args.prompt_file).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        print(f"✗ 找不到提示词文件: {args.prompt_file}"); sys.exit(1)

    # 2) 解析 checkbox
    all_tasks = parse_checkboxes(args.progress_file)
    todo = [t for t in all_tasks if t["status"] == "pending"
            and not t["is_blacklist"]]

    if not todo:
        print("🎉 所有任务已完成！"); return

    print(f"总计 {len(all_tasks)} 项，待处理 {len(todo)} 项"
          f"（已跳过 {len(all_tasks) - len(todo)} 项）\n")

    if args.dry_run:
        print("🔍 待处理列表：")
        for t in todo:
            fp = find_test_file(t["name"]) or "(未找到文件)"
            r = f"  [{t['reason']}]" if t["reason"] else ""
            print(f"  {fp}{r}")
        return

    # 3) 逐一处理
    ok = fail = 0
    for idx, task in enumerate(todo, 1):
        prompt = build_prompt(template, task)
        fp = find_test_file(task["name"]) or task["name"]
        r = f" ({task['reason']})" if task["reason"] else ""
        print(f"\n{'='*60}")
        print(f"[{datetime.now():%H:%M:%S}] 任务 {idx}/{len(todo)}: {fp}{r}")
        print(f"{'='*60}")
        cmd = ["copilot", "-p", prompt, "--allow-all-tools", "--resume"]
        print(f"执行指令： {" ".join(cmd)}")

        env=os.environ.copy()
        env["COPILOT_PROVIDER_TYPE"]="anthropic"
        env["COPILOT_PROVIDER_BASE_URL"]="https://api.deepseek.com/anthropic"
        env["COPILOT_PROVIDER_API_KEY"]="sk-3616ac9fb60c4d05b01a87f164cd43be"
        env["COPILOT_MODEL"]="deepseek-v4-pro"
        env["COPILOT_MODEL"]="deepseek-v4-flash"
        env["COPILOT_PROVIDER_MAX_PROMPT_TOKENS"]="840000"
        env["COPILOT_PROVIDER_MAX_OUTPUT_TOKENS"]="128000"
        env["COPILOT_OFFLINE"]="true"

        rc = subprocess.run(cmd, env=env).returncode

        if rc == 0:
            ok += 1
            print(f"\n✅ 完成")
        else:
            fail += 1
            print(f"\n❌ copilot 退出码 {rc}")

        if idx < len(todo):
            print(f"\n⏳ 等待 {args.wait} 秒…")
            time.sleep(args.wait)

    print(f"\n{'='*60}")
    print(f"完成: {ok}  失败: {fail}  (共 {len(todo)} 个任务)")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n⚠️ 用户中断"); sys.exit(0)

