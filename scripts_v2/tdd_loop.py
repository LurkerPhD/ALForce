#!/usr/bin/env python3
"""scripts_v2/tdd_loop.py — deterministic TDD fix loop (v2).

Reads todo_v2.md, fixes each open entry via the constrained agent workflow
(fixed task book + report contract + script-side checks), commits src/
itself, and never touches tests/ or todo_v2.md except to mark done/skip.

Usage:
  python3 scripts_v2/tdd_loop.py [--agent PROFILE] [--max-iterations N]
                                 [--max-entry-attempts N] [-j N]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts' / 'util'))

from edd.tdd import commit_entry, run_loop  # noqa: E402
from edd import todo_v2  # noqa: E402
from edd.config import PROJECT_ROOT  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description='DeepF2C TDD 修复循环 (v2)')
    ap.add_argument('--agent', default=None,
                    help='agent profile 名称(默认: config.json 第一个 profile)')
    ap.add_argument('--max-iterations', type=int, default=100,
                    help='全局循环上限(防死循环, 默认 100)')
    ap.add_argument('--max-entry-attempts', type=int, default=5,
                    help='单条目连续失败上限, 超过标记 skip(默认 5)')
    ap.add_argument('--entry', default=None,
                    help='只处理指定条目 id(供 edd fix 流程聚焦调用)')
    ap.add_argument('--commit', metavar='ENTRY_ID', default=None,
                    help='人工补录提交:校验报告契约+条目 done 后提交 src/')
    ap.add_argument('--reopen', metavar='ENTRY_ID', default=None,
                    help='把 skip 条目重新打开为 open(人工决策)')
    ap.add_argument('-j', '--jobs', type=int, default=16,
                    help='并行构建任务数(默认 16)')
    args = ap.parse_args()
    if args.commit:
        return commit_entry(args)
    if args.reopen:
        try:
            todo_v2.mark_reopen(PROJECT_ROOT / 'todo_v2.md', args.reopen)
            print(f"条目 {args.reopen} 已重新打开为 open")
            return 0
        except todo_v2.TodoFormatError as e:
            print(f"ERROR: {e}")
            return 2
    return run_loop(args)


if __name__ == '__main__':
    sys.exit(main())
