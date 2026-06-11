#!/usr/bin/env python3
"""
Copilot Task Runner - 逐条处理 PROGRESS.md 中的未完成任务

功能：
1. 读取 PROGRESS.md 文件
2. 找出所有未完成的 checkbox（格式：[ ] 任务描述）
3. 跳过已完成的 checkbox（[x]）
4. 按顺序逐个调用 copilot -p 处理
5. 自动限流控制（每次调用后等待）
6. 支持 --dry-run 模式，仅预览不实际执行
"""

import subprocess
import sys
import re
import time
import argparse
import os
from datetime import datetime

# ========== 配置区 ==========
PROGRESS_FILE = "PROGRESS.md"      # 进度文件路径
PROMPT_FILE = "prompt.txt"         # 提示词模板文件路径
WAIT_SECONDS = 5                   # 每次调用后的等待时间（秒），避免限流
# ===========================


def parse_arguments():
    """解析命令行参数"""
    parser = argparse.ArgumentParser(
        description='逐条处理 PROGRESS.md 中的未完成任务',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例：
  python3 copilot_runner.py              # 正常执行
  python3 copilot_runner.py --dry-run    # 预览模式，不实际执行
  python3 copilot_runner.py --wait 60    # 设置等待时间为60秒
        """
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='预览模式：只显示将要执行的任务，不实际调用 copilot'
    )
    parser.add_argument(
        '--wait',
        type=int,
        default=WAIT_SECONDS,
        help=f'设置每次调用后的等待时间（秒），默认 {WAIT_SECONDS} 秒'
    )
    parser.add_argument(
        '--progress-file',
        type=str,
        default=PROGRESS_FILE,
        help=f'指定进度文件路径，默认 {PROGRESS_FILE}'
    )
    parser.add_argument(
        '--prompt-file',
        type=str,
        default=PROMPT_FILE,
        help=f'指定提示词模板文件路径，默认 {PROMPT_FILE}'
    )
    
    return parser.parse_args()


def load_prompt_template(prompt_path):
    """加载 prompt.txt 模板内容"""
    try:
        with open(prompt_path, 'r', encoding='utf-8') as f:
            return f.read().strip()
    except FileNotFoundError:
        print(f"错误：找不到提示词文件 {prompt_path}")
        sys.exit(1)


def parse_checkboxes(md_path):
    """
    解析 PROGRESS.md，提取所有 checkbox 行
     
    新格式：
      [x] testname           — 已PASS
      [ ] testname (原因)    — 失败带原因
      [ ] testname            — 失败不带原因
     
    返回格式：
    [
        {"status": "done", "text": "testname", "reason": "", "line_num": 10},
        {"status": "pending", "text": "testname", "reason": "输出不一致", "line_num": 15},
        ...
    ]
    """
    try:
        with open(md_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
    except FileNotFoundError:
        print(f"错误：找不到进度文件 {md_path}")
        sys.exit(1)
    
    checkboxes = []
    checkbox_pattern = re.compile(r'^.*?\[([ xX])\]\s+(.+)$')
    
    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        # 跳过统计表行和分隔线
        if stripped.startswith('|') or stripped.startswith('---'):
            continue
        match = checkbox_pattern.match(stripped)
        if match:
            status_char = match.group(1).lower()
            raw_text = match.group(2).strip()
            
            # 提取测试名和原因： "testname (原因)" → name="testname", reason="原因"
            reason = ""
            text = raw_text
            paren = raw_text.rfind('(')
            if paren > 0 and raw_text.endswith(')'):
                text = raw_text[:paren].strip()
                reason = raw_text[paren+1:-1].strip()
            
            status = "done" if status_char == 'x' else "pending"
            checkboxes.append({
                "status": status,
                "text": text,
                "reason": reason,
                "line_num": idx,
            })
    
    return checkboxes


def preview_task(task_index, total_tasks, task_text, full_prompt):
    """预览任务（dry-run 模式）"""
    print(f"\n{'='*60}")
    print(f"[预览模式] 任务 {task_index}/{total_tasks}")
    print(f"任务描述: {task_text}")
    print(f"\n完整 Prompt:")
    print("-" * 40)
    print(full_prompt)
    print("-" * 40)
    print(f"将要执行的命令:")
    print(f"  copilot -p \"{full_prompt[:100]}...\" --allow-all-tools")
    print(f"{'='*60}")


def run_copilot(task_prompt, task_index, total_tasks, task_text, dry_run=False):
    """调用 copilot -p 执行单个任务"""
    print(f"\n{'='*60}")
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}]")
    
    if dry_run:
        print(f"[预览模式] 任务 {task_index}/{total_tasks}:")
        print(f"  {task_text[:100]}{'...' if len(task_text) > 100 else ''}")
        print(f"Prompt 长度: {len(task_prompt)} 字符")
        print(f"{'='*60}")
        return True
    
    print(f"正在处理任务 {task_index}/{total_tasks}:")
    print(f"  {task_text[:100]}{'...' if len(task_text) > 100 else ''}")
    print(f"完整 Prompt: {task_prompt[:200]}...")
    print(f"{'='*60}")
    
    cmd = [
        "copilot",
        "-p", task_prompt,
        "--allow-all-tools",
        "--continue"
    ]
    
    try:
        # 使用 Popen 实时输出
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1
        )
        
        # 实时打印输出
        for line in process.stdout:
            print(line, end='', flush=True)
        
        return_code = process.wait()
        
        if return_code == 0:
            print(f"\n✅ 任务 {task_index} 完成")
            return True
        else:
            print(f"\n❌ 任务 {task_index} 失败，退出码: {return_code}")
            return False
            
    except FileNotFoundError:
        print("错误：找不到 'copilot' 命令。请确保已安装 GitHub Copilot CLI")
        print("安装命令: npm install -g @github/copilot")
        sys.exit(1)
    except Exception as e:
        print(f"执行出错: {e}")
        return False


def main():
    """主函数"""
    # 解析命令行参数
    args = parse_arguments()
    
    # 使用命令行参数覆盖配置
    progress_file = args.progress_file
    prompt_file = args.prompt_file
    wait_seconds = args.wait
    dry_run = args.dry_run
    
    mode_str = "🔍 预览模式（DRY-RUN）" if dry_run else "🚀 执行模式"
    print(f"{mode_str}")
    print(f"进度文件: {progress_file}")
    print(f"提示词模板: {prompt_file}")
    print(f"等待间隔: {wait_seconds} 秒")
    print("-" * 60)
    
    # 1. 加载提示词模板
    prompt_template = load_prompt_template(prompt_file)
    
    # if dry_run:
    #     print(f"\n📄 提示词模板内容预览:")
    #     print("-" * 40)
    #     print(prompt_template[:500])
    #     if len(prompt_template) > 500:
    #         print(f"... (共 {len(prompt_template)} 字符)")
    #     print("-" * 40)
    
    # 2. 解析所有 checkbox
    all_tasks = parse_checkboxes(progress_file)
    pending_tasks = [t for t in all_tasks if t["status"] == "pending"]
    
    if not pending_tasks:
        print("🎉 所有任务都已完成！无事可做。")
        return
    
    # ── 跳过黑名单案例 ──
    before = len(pending_tasks)
    pending_tasks = [t for t in pending_tasks if "黑名单" not in t["reason"]]
    skipped = before - len(pending_tasks)
    
    print(f"\n共发现 {len(all_tasks)} 个 checkbox")
    print(f"其中已完成: {len(all_tasks) - len(pending_tasks)} 个")
    if skipped:
        print(f"⏭️  黑名单跳过: {skipped} 个")
    print(f"待处理: {len(pending_tasks)} 个")
    
    if dry_run:
        print("\n📋 待处理任务列表预览:")
        for idx, task in enumerate(pending_tasks, start=1):
            print(f"  [{idx}] {task['text'][:80]}{'...' if len(task['text']) > 80 else ''}")
    
    # 3. 逐个处理未完成的任务
    processed_count = 0
    failed_tasks = []
    
    for idx, task in enumerate(pending_tasks, start=1):
        # 构造完整的 prompt：使用干净的测试名（不含括号原因）
        test_name = task['text']
        if test_name.endswith('.f') or test_name.endswith('.f90'):
            test_path = test_name
        else:
            # 检查 test/ 下是否存在
            test_dir = os.path.join(os.path.dirname(os.path.abspath(progress_file)), 'test')
            if os.path.exists(os.path.join(test_dir, f"{test_name}.f")):
                test_path = f"test/{test_name}.f"
            elif os.path.exists(os.path.join(test_dir, f"{test_name}.f90")):
                test_path = f"test/{test_name}.f90"
            else:
                test_path = test_name
        prompt_task = f"[ ] `{test_path}`" + (f" ({task['reason']})" if task['reason'] else "")
        full_prompt = f"{prompt_template}\n\n处理案例: {prompt_task}"
        
        # 执行或预览
        if dry_run:
            # preview_task(idx, len(pending_tasks), task['text'], full_prompt)
            processed_count += 1
            # dry-run 模式下也模拟等待，但时间很短
            if idx < len(pending_tasks):
                print(f"\n⏳ 预览模式：处理案例: {task['text']}, 模拟等待 1 秒...")
                time.sleep(1)
        else:
            success = run_copilot(full_prompt, idx, len(pending_tasks), task['text'], dry_run=False)
            
            if success:
                processed_count += 1
            else:
                failed_tasks.append({
                    "index": idx,
                    "text": task['text']
                })
                print(f"\n⚠️ 任务 {idx} 失败，继续处理下一个...")
            
            # 等待，避免限流（最后一个任务不需要等待）
            if idx < len(pending_tasks):
                print(f"\n⏳ 等待 {wait_seconds} 秒后继续...")
                time.sleep(wait_seconds)
    
    # 5. 输出总结
    print("\n" + "="*60)
    if dry_run:
        print("🔍 预览完成！")
        print(f"预览任务数: {processed_count} 个")
        print(f"待处理总数: {len(pending_tasks)} 个")
        print("\n如需实际执行，请去掉 --dry-run 参数重新运行：")
        print("  python3 copilot_runner.py")
    else:
        print("📊 执行完成！")
        print(f"成功处理: {processed_count} 个任务")
        print(f"失败: {len(failed_tasks)} 个任务")
        
        if failed_tasks:
            print("\n❌ 失败的任务列表：")
            for ft in failed_tasks:
                print(f"  [{ft['index']}] {ft['text'][:80]}...")
    
    print("="*60)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n⚠️ 用户中断执行。")
        sys.exit(0)
