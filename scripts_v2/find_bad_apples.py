#!/usr/bin/env python3
"""scripts_v2/find_bad_apples.py — bisect to locate problem stems.

After a large batch conversion, quickly find which stems' .cpp files break
the build or benchmark: split the PASS set into batches, build+benchmark
each batch, failing batches split until single stems are isolated.

Suspect stems are first partitioned into MODULE/USE dependency layers,
then each layer is bisected depth-first.

Usage:
  python3 scripts_v2/find_bad_apples.py [-c f2c_nastran95.json]
      [--batches N] [--resume]
      [--fix] [--agent PROFILE] [-j N] [-m debug|release]
"""


import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts_v2' / 'util'))

from edd import config, runner  # noqa: E402
from edd.mod import PAUSE_EXIT_CODE  # noqa: E402
from agent_runner import list_agent_names  # noqa: E402


def run_bisect_workflow(args: argparse.Namespace) -> int:
    """Thin-client entry point that drives ``BisectWorkflow`` on Temporal."""
    from orch.bisect_workflow import BisectWorkflow, build_bisect_input
    from orch.client import connect_client, start_workflow
    from orch.signals import (
        DEFAULT_ADDRESS,
        DEFAULT_NAMESPACE,
        DEFAULT_TASK_QUEUE,
        WorkflowStatus,
    )

    if not getattr(args, 'repo_root', None):
        args.repo_root = str(config.PROJECT_ROOT)
    wf_input = build_bisect_input(args)
    cfg_stem = Path(args.config).stem if getattr(args, 'config', None) else 'default'
    wf_id = (
        getattr(args, 'workflow_id', None)
        or f"alforce-bisect-{cfg_stem}-{time.strftime('%Y%m%d-%H%M%S')}"
    )
    address = getattr(args, 'address', DEFAULT_ADDRESS)
    namespace = getattr(args, 'namespace', DEFAULT_NAMESPACE)
    task_queue = getattr(args, 'task_queue', DEFAULT_TASK_QUEUE)

    async def _exec() -> int:
        client = await connect_client(address, namespace=namespace)
        handle = await start_workflow(
            client,
            BisectWorkflow.run,
            wf_input,
            workflow_id=wf_id,
            task_queue=task_queue,
        )
        res = await handle.result()
        status = (
            res.get('status')
            if isinstance(res, dict)
            else getattr(res, 'status', '')
        )
        exit_code = (
            res.get('exit_code')
            if isinstance(res, dict)
            else getattr(res, 'exit_code', None)
        )
        if exit_code is not None:
            return int(exit_code)
        if status == WorkflowStatus.PAUSED.value:
            return PAUSE_EXIT_CODE
        if status == WorkflowStatus.COMPLETED.value:
            return 0
        return 1

    return asyncio.run(_exec())


def main() -> None:
    ap = argparse.ArgumentParser(
        description='find_bad_apples — bisect to locate problem stems')
    ap.add_argument('--config', '-c', default='f2c_nastran95.json',
                    help='Path to project JSON config')
    ap.add_argument('--batches', type=int, default=3,
                    help='Batches per level (default 3)')
    ap.add_argument('--target', '-t', nargs='*', default=['PASS'],
                    help='Stem states to bisect (default: PASS).  Use e.g. '
                         'TODO BUILD_FAIL DIFF to target all stems in those '
                         'states.')
    ap.add_argument('--all-cpp', action='store_true',
                    help='Start by testing ALL stems as C++, then bisect on '
                         'failure.  Overrides --target; ignored with --resume.')
    ap.add_argument('--resume', action='store_true',
                    help='Resume from the last checkpoint (incompatible with '
                         'a non-default --target)')
    ap.add_argument('--fix', action='store_true',
                    help='Auto-fix isolated bad apples by running the same '
                         'error-to-test → tdd → reconvert flow as edd_loop')
    agent_choices = list_agent_names()
    ap.add_argument('--agent', default=agent_choices[0], choices=agent_choices,
                    help='Agent profile name (default: config.json first profile)')
    ap.add_argument('--mode', '-m', choices=['debug', 'release'],
                    default='release')
    ap.add_argument('--temporal', action='store_true', default=True,
                    help=argparse.SUPPRESS)
    ap.add_argument('--max-batches', type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument('--address', default='127.0.0.1:7233', help=argparse.SUPPRESS)
    ap.add_argument('--namespace', default='default', help=argparse.SUPPRESS)
    ap.add_argument('--task-queue', default='alforce', help=argparse.SUPPRESS)
    ap.add_argument('--workflow-id', default=None, help=argparse.SUPPRESS)
    ap.add_argument('--db', default=None, help=argparse.SUPPRESS)
    ap.add_argument('--dry-run', action='store_true', help=argparse.SUPPRESS)
    args = ap.parse_args()

    # Parallelism is a policy, not a knob: every build task takes all
    # logical cores.  There is no --jobs flag and no config override, so no
    # caller can quietly pin this to 1 (which `cfg['jobs'] or 1` did for
    # every config shipping a null "jobs" — the normal spelling — and made
    # the LAPACK origin build run one f951 at a time on a 24-core box).
    # Parallelism across tests is the flow's build (ninja -j), not a knob.
    args.jobs = runner._resolve_jobs(None)

    sys.exit(run_bisect_workflow(args))


if __name__ == '__main__':
    main()
