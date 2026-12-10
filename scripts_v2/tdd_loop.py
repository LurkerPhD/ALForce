#!/usr/bin/env python3
"""scripts_v2/tdd_loop.py — deterministic TDD fix flow (v2, flow-composed).

Runs the TDD_FLOW: every open todo_v2.yml entry goes through the fixed
agent sequence (task book → report contract → git guard → regression →
full-suite gate → done → commit), with unbounded per-entry attempts — an
entry stays open until verification passes, never skipped for exhausting
attempts.  Committing is independent of marking done: a failed/skipped
commit leaves the entry done (the external harness may own the commit).

Usage:
  python3 scripts_v2/tdd_loop.py [--agent PROFILE] [--max-iterations N]
                                 [-j N]
                                 [--entry ID] [--commit ID] [--reopen ID]
"""


import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts_v2' / 'util'))

import scripts_v2  # noqa: E402,F401  (bootstraps the ALCorpora submodule path)
from alcorpora.verify import log  # noqa: E402
from alcorpora.verify.log import Action  # noqa: E402
from edd import todo_v2  # noqa: E402
from edd.config import PROJECT_ROOT  # noqa: E402
from edd.mod import (FlowCtx, ABORT, AGENT_FAILED, PAUSED,  # noqa: E402
                     AGENT_EXIT_CODE, PAUSE_EXIT_CODE, run_flow)
from edd.modules import tdd_mods  # noqa: E402 (registers modules)
from edd.tdd import commit_entry  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description='ALForce TDD 修复循环 (v2)')
    ap.add_argument('--agent', default=None,
                    help='agent profile 名称(默认: config.json 第一个 profile)')
    ap.add_argument('--max-iterations', type=int, default=100,
                    help='全局循环上限(防死循环, 默认 100; 只限制处理的条目数,'
                         '不限制单条目尝试次数)')
    ap.add_argument('--entry', default=None,
                    help='只处理指定条目 id(独立调试用;edd fix 流程已改为'
                         '全量清空 todo_v2.md,不再传 --entry)')
    ap.add_argument('--commit', metavar='ENTRY_ID', default=None,
                    help='人工补录提交:校验报告契约+条目 done 后提交 src/')
    ap.add_argument('--reopen', metavar='ENTRY_ID', default=None,
                    help='把 skip 条目重新打开为 open(人工决策)')
    ap.add_argument('--pause-request', type=Path, help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.commit:
        return commit_entry(args)
    if args.reopen:
        try:
            todo_v2.mark_reopen(PROJECT_ROOT / 'todo_v2.yml', args.reopen)
            log.action(f"条目 {args.reopen} 已重新打开为 open", indent=0,
                       action=Action.OK)
            return 0
        except todo_v2.TodoFormatError as e:
            log.action(f"ERROR: {e}", indent=0, action=Action.ERROR)
            return 2

    ctx = FlowCtx(args=args, root=PROJECT_ROOT,
                  todo_path=PROJECT_ROOT / 'todo_v2.yml')
    if getattr(args, 'entry', None):
        # Focus mode: loop on the named entry until it is done in
        # todo_v2.yml (re-read each iteration, no snapshot).  A failed
        # attempt leaves it open and the loop retries; the full-regression
        # sync moves it to done when it finally passes.
        flow = ['todo_parse',
                {'loop': 'focus_loop',
                 'cond': tdd_mods.focus_still_open,
                 'max_iter': args.max_iterations,
                 'body': [
                     'todo_focus_entry',
                     'agent_tdd_task',
                     'check_new_tests',
                     'check_report_contract',
                     'check_git_guard',
                     {'branch': 'verify_kind',
                      'selector': tdd_mods.entry_kind,
                      'cases': {'unit': ['unit_pytest'],
                                'default': ['verify_regression']}},
                     'verify_full_regression',
                     'commit_src',
                 ]}]
    else:
        flow = tdd_mods.tdd_flow(args)
    sig = run_flow(ctx, flow)
    # NEXT = flow ran to completion, EXIT = normal early stop → success;
    # ABORT is the only ordinary failure signal.  AGENT_FAILED is its own
    # status so the parent EDD flow can recognise it and stop, not retry.
    if sig == AGENT_FAILED:
        return AGENT_EXIT_CODE
    if sig == PAUSED:
        return PAUSE_EXIT_CODE
    return 0 if sig != ABORT else 1


if __name__ == '__main__':
    sys.exit(main())
