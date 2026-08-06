#!/usr/bin/env python3
"""scripts_v2/tdd_loop.py — deterministic TDD fix flow (v2, flow-composed).

Runs the TDD_FLOW: every open todo_v2.yml entry goes through the fixed
agent sequence (task book → report contract → git guard → regression →
full-suite gate → commit → done), bounded per-entry attempts.

Usage:
  python3 scripts_v2/tdd_loop.py [--agent PROFILE] [--max-iterations N]
                                 [--max-entry-attempts N] [-j N]
                                 [--entry ID] [--commit ID] [--reopen ID]
"""


import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts' / 'util'))

from edd import log, todo_v2  # noqa: E402
from edd.config import PROJECT_ROOT  # noqa: E402
from edd.mod import FlowCtx, EXIT, ABORT, run_flow  # noqa: E402
from edd.modules import tdd_mods  # noqa: E402 (registers modules)
from edd.tdd import commit_entry  # noqa: E402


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
            todo_v2.migrate_legacy(PROJECT_ROOT / 'todo_v2.md',
                                    PROJECT_ROOT / 'todo_v2.yml')
            todo_v2.mark_reopen(PROJECT_ROOT / 'todo_v2.yml', args.reopen)
            log.ok(f"条目 {args.reopen} 已重新打开为 open", indent=0)
            return 0
        except todo_v2.TodoFormatError as e:
            log.error(f"ERROR: {e}", indent=0)
            return 2

    ctx = FlowCtx(args=args, root=PROJECT_ROOT,
                  todo_path=PROJECT_ROOT / 'todo_v2.yml')
    if getattr(args, 'entry', None):
        # Focus mode: only the named entry, bounded attempt series.
        flow = ['todo_parse', 'todo_focus_entry',
                {'loop': 'attempt_loop',
                 'cond': tdd_mods.entry_not_done,
                 'max_iter': args.max_entry_attempts,
                 'body': [
                     'agent_tdd_task',
                     'check_report_contract',
                     'check_git_guard',
                     {'branch': 'verify_kind',
                      'selector': tdd_mods.entry_kind,
                      'cases': {'unit': ['unit_pytest'],
                                'default': ['verify_regression']}},
                     'verify_full_regression',
                     'commit_src',
                     'todo_mark_done',
                     'todo_bump_retries',
                 ]},
                'todo_mark_skip_if_exhausted']
    else:
        flow = tdd_mods.tdd_flow(args)
    sig = run_flow(ctx, flow)
    # NEXT = flow ran to completion, EXIT = normal early stop → success;
    # ABORT is the only failure signal.
    return 0 if sig != ABORT else 1


if __name__ == '__main__':
    sys.exit(main())
