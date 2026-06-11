#!/usr/bin/env python3
"""
Copilot Task Runner - 逐条处理 PROGRESS.md 中的未完成任务

功能：
1. 读取 PROGRESS.md 文件
2. 找出所有未完成的 checkbox（格式：[ ] 任务描述）
3. 跳过已完成的 checkbox（[x]）
4. 按顺序逐个调用 copilot -p 处理
5. 支持断点续跑（通过已完成状态文件）
6. 自动限流控制（每次调用后等待）
7. 支持 --dry-run 模式，仅预览不实际执行
"""

import subprocess
import sys
import re
import time
import argparse
from pathlib import Path
from datetime import datetime

# ========== 配置区 ==========
PROGRESS_FILE = "PROGRESS.md"      # 进度文件路径
PROMPT_FILE = "prompt.txt"         # 提示词模板文件路径
DONE_RECORD_FILE = "tasks_done.txt"  # 记录已完成任务的索引（用于断点续跑）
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
  python3 copilot_runner.py --reset      # 重置进度，重新处理所有任务
  python3 copilot_runner.py --wait 60    # 设置等待时间为60秒
        """
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='预览模式：只显示将要执行的任务，不实际调用 copilot'
    )
    parser.add_argument(
        '--reset',
        action='store_true',
        help='重置进度：清空已完成任务记录，重新处理所有未完成任务'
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
    
    返回格式：
    [
        {"status": "done", "text": "已完成的任务描述", "line_num": 10},
        {"status": "pending", "text": "未完成的任务描述", "line_num": 15},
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
    checkbox_pattern = re.compile(r'^.*?-\s*\[([ xX])\]\s*(.+)$')
    
    for idx, line in enumerate(lines, start=1):
        match = checkbox_pattern.match(line.strip())
        if match:
            status_char = match.group(1).lower()
            task_text = match.group(2).strip()

            if "⏳ GFORTRAN" in task_text:
                continue
            
            status = "done" if status_char == 'x' else "pending"
            checkboxes.append({
                "status": status,
                "text": task_text,
                "line_num": idx,
                "raw_line": line.rstrip()
            })
    
    return checkboxes


def load_done_indices(done_file):
    """加载已完成的任务索引（用于断点续跑）"""
    if not Path(done_file).exists():
        return set()
    
    with open(done_file, 'r', encoding='utf-8') as f:
        return {int(line.strip()) for line in f if line.strip().isdigit()}


def save_done_index(done_file, index):
    """保存已完成的任务索引"""
    with open(done_file, 'a', encoding='utf-8') as f:
        f.write(f"{index}\n")


def reset_progress(done_file):
    """重置进度：清空已完成任务记录文件"""
    if Path(done_file).exists():
        Path(done_file).unlink()
        print(f"✅ 已重置进度文件: {done_file}")
    else:
        print(f"ℹ️ 进度文件不存在，无需重置")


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
        '--resume=battle'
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
    
    # 处理重置进度
    if args.reset:
        reset_progress(DONE_RECORD_FILE)
        if dry_run:
            print("预览模式：已重置进度文件（模拟）")
        if not dry_run and not args.dry_run:
            # 如果只是重置，可以继续执行，或者退出让用户重新运行
            print("进度已重置，继续执行任务...")
    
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
    
    print(f"\n共发现 {len(all_tasks)} 个 checkbox")
    print(f"其中已完成: {len(all_tasks) - len(pending_tasks)} 个")
    print(f"待处理: {len(pending_tasks)} 个")
    
    if dry_run:
        print("\n📋 待处理任务列表预览:")
        for idx, task in enumerate(pending_tasks, start=1):
            print(f"  [{idx}] {task['text'][:80]}{'...' if len(task['text']) > 80 else ''}")
    
    # 3. 加载断点记录（dry-run 模式下也加载，用于预览哪些会被跳过）
    done_indices = load_done_indices(DONE_RECORD_FILE)
    
    if done_indices:
        print(f"\n📌 已完成的断点记录: {sorted(done_indices)}")
        print(f"   这些任务将被跳过")
    
    # 4. 逐个处理未完成的任务（跳过已记录的）
    processed_count = 0
    failed_tasks = []
    skipped_count = 0
    
    for idx, task in enumerate(pending_tasks, start=1):
        # 检查断点：如果这个任务已完成过，跳过
        if idx in done_indices:
            if not dry_run:
                print(f"⏭️ 跳过已完成的任务 {idx}/{len(pending_tasks)}: {task['text'][:50]}...")
            else:
                print(f"\n[预览] 跳过已完成的任务 {idx}: {task['text'][:50]}...")
            skipped_count += 1
            continue
        
        # 构造完整的 prompt
        full_prompt = f"{prompt_template}\n\n处理案例: {task['text']}"
        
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
                save_done_index(DONE_RECORD_FILE, idx)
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
        print(f"跳过（已完成）: {skipped_count} 个")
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
            print(f"\n重新运行脚本将自动重试这些失败的任务（因为未记录到 tasks_done.txt）")
        
        print(f"\n断点记录文件: {DONE_RECORD_FILE}")
        print(f"如需重新处理所有任务，请运行: python3 copilot_runner.py --reset")
    
    print("="*60)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n⚠️ 用户中断执行。已完成的任务已保存，重新运行将继续处理未完成的任务。")
        sys.exit(0)