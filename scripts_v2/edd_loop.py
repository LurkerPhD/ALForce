#!/usr/bin/env python3
"""scripts_v2/edd_loop.py — EDD incremental replacement engine (v2).

The main flow (EDD_FLOW) is a composition of atomic modules: setup →
baseline/stem iteration loop → summary.  CLI-compatible with v1.

Usage:
  python3 scripts_v2/edd_loop.py <resume|reset|retry|allcpp> \
      -c f2c_nastran95.json [--fix] [-k] [-s clean|overwrite|rotate]
                                 [--advance N] [-m debug|release]
  python3 scripts_v2/edd_loop.py stop -c f2c_nastran95.json

  The positional command chooses the initial state or requests a stop:
    resume  continue from the saved f2c_state
    reset   mark every stem TODO and convert from scratch
    retry   reset non-PASS stems to TODO and continue
    allcpp  quick pure-C++ regression check (all stems PASS → baseline
            builds + benchmarks the whole tree as C++)
"""


import argparse
import asyncio
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts_v2' / 'util'))

from agent_runner import list_agent_names  # noqa: E402

from edd import config, events, lock, runner, state as st, store  # noqa: E402
from alcorpora.verify import log  # noqa: E402
from alcorpora.verify.log import Action  # noqa: E402
from edd.context import EddContext  # noqa: E402
from edd.mod import (ABORT, AGENT_FAILED, AGENT_EXIT_CODE, PAUSED,  # noqa: E402
                     PAUSE_EXIT_CODE, run_flow)
from edd.pause import PauseControl  # noqa: E402
from edd.modules import edd_mods  # noqa: E402 (registers all modules)


def run_edd_workflow(args: argparse.Namespace) -> int:
    """Thin-client entry point that drives ``EddWorkflow`` on Temporal."""
    from orch.client import (
        connect_client,
        list_running_workflows,
        signal_stop,
        start_workflow,
    )
    from orch.edd_types import EddWorkflowInput
    from orch.edd_workflow import EddWorkflow
    from orch.signals import (
        DEFAULT_ADDRESS,
        DEFAULT_NAMESPACE,
        DEFAULT_TASK_QUEUE,
        WorkflowStatus,
    )

    address = getattr(args, 'address', DEFAULT_ADDRESS)
    namespace = getattr(args, 'namespace', DEFAULT_NAMESPACE)
    task_queue = getattr(args, 'task_queue', DEFAULT_TASK_QUEUE)

    if args.start == 'stop':
        async def _stop() -> int:
            client = await connect_client(address, namespace=namespace)
            wf_id = getattr(args, 'workflow_id', None)
            targets = [wf_id] if wf_id else await list_running_workflows(
                client, task_queue=task_queue
            )
            if not targets:
                log.action('No running EDD workflows found', action=Action.ERROR)
                return 1
            for tid in targets:
                await signal_stop(client, tid, reason='edd_loop stop')
                log.action(f'Sent request_stop to {tid}', action=Action.INFO)
            return 0

        return asyncio.run(_stop())

    cfg_path = config.resolve_corpus_config_path(args.config)
    repo_root = str(
        Path(getattr(args, 'repo_root', None) or config.PROJECT_ROOT).resolve()
    )
    db_path = (
        str(Path(args.db).resolve()) if getattr(args, 'db', None) else ''
    )
    jobs = getattr(args, 'jobs', None) or runner._resolve_jobs(None)
    wf_input = EddWorkflowInput(
        config_path=str(Path(cfg_path).resolve()),
        repo_root=repo_root,
        db_path=db_path,
        corpus=getattr(args, 'corpus', '') or '',
        action=args.start,
        mode=args.mode,
        agent=args.agent or '',
        strategy=args.strategy,
        fix=bool(args.fix),
        keep_going=bool(args.keep_going),
        advance=args.advance,
        fresh=bool(args.fresh),
        dry_run=bool(getattr(args, 'dry_run', False)),
        jobs=int(jobs),
    )
    wf_id = (
        getattr(args, 'workflow_id', None)
        or f"alforce-edd-{Path(cfg_path).stem}-{time.strftime('%Y%m%d-%H%M%S')}"
    )

    async def _exec() -> int:
        client = await connect_client(address, namespace=namespace)
        handle = await start_workflow(
            client,
            EddWorkflow.run,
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
        description='edd-loop v2 — 1-by-1 Incremental Replacement Engine')
    ap.add_argument('--config', '-c', default='f2c_nastran95.json',
                    help='Path to project JSON config')
    ap.add_argument('--fresh', action='store_true',
                    help='Wipe target directory clean before starting')
    ap.add_argument(
        'start', choices=['resume', 'reset', 'retry', 'allcpp', 'stop'],
        help='Initial state mode (required positional): '
             'resume = continue from the saved f2c_state; '
             'reset = mark every stem TODO and convert from scratch; '
             'retry = reset non-PASS stems to TODO and continue; '
             'allcpp = quick pure-C++ regression check — assume every stem '
             'is already converted (all PASS) so the baseline builds + '
             'benchmarks the whole tree as C++; a green baseline exits '
             '(regression free), a failing one aborts.')
    ap.add_argument('-k', '--keep-going', action='store_true',
                    help='Continue after failures')
    ap.add_argument('--fix', action='store_true',
                    help='Auto-fix single-stem failures on FAIL/DIFF/TIMEOUT '
                         '(baseline is status-confirmation only; full-C++ '
                         'build repair runs via full_cpp_sweep.py)')
    agent_choices = list_agent_names()
    ap.add_argument('--agent', default=agent_choices[0], choices=agent_choices,
                    help='Agent profile name (default: config.json first profile)')
    ap.add_argument('--incremental', '-i', action='store_true',
                    help='Incremental build (preserve .o files)')
    ap.add_argument('-s', '--strategy', choices=['clean', 'overwrite', 'rotate'],
                    default='overwrite',
                    help='Build strategy (default: overwrite)')
    ap.add_argument('--mode', '-m', choices=['debug', 'release'], default='debug',
                    help='Build mode')
    ap.add_argument('--advance', type=int, default=None,
                    help='Number of stems to process (-1 = unlimited)')
    ap.add_argument('--temporal', action='store_true',
                    help='Run through Temporal EddWorkflow (requires server & worker)')
    ap.add_argument('--address', default='127.0.0.1:7233', help=argparse.SUPPRESS)
    ap.add_argument('--namespace', default='default', help=argparse.SUPPRESS)
    ap.add_argument('--task-queue', default='alforce', help=argparse.SUPPRESS)
    ap.add_argument('--workflow-id', default=None, help=argparse.SUPPRESS)
    ap.add_argument('--db', default=None, help=argparse.SUPPRESS)
    ap.add_argument('--repo-root', default=None, help=argparse.SUPPRESS)
    ap.add_argument('--corpus', default='', help=argparse.SUPPRESS)
    ap.add_argument('--dry-run', action='store_true', help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.temporal:
        sys.exit(run_edd_workflow(args))

    # Positional ``start`` is the single source of truth for the initial
    # state; derive the boolean flags the EDD modules consume.
    args.resume = args.start == 'resume'
    args.reset = args.start == 'reset'
    args.retry = args.start == 'retry'
    args.all_cpp = args.start == 'allcpp'

    # Resolution is DEFERRED: a corpus whose plan comes from a compile
    # database (LAPACK) declares a file that is a BUILD ARTIFACT — it appears
    # only when the flow's reference build runs.  The flow resolves the plan
    # in edd_resolve_plan, between that build and the conversion that reads it.
    cfg = config.load_config(config.resolve_corpus_config_path(args.config), resolve_plan_now=False)
    target_dir = cfg['target_dir']
    pause = PauseControl(target_dir)
    if args.start == 'stop':
        try:
            pause.request()
        except FileNotFoundError:
            ap.error(f'EDD target does not exist: {target_dir}')
        log.action(f'Stop requested at the next EDD checkpoint: {target_dir}',
                   action=Action.INFO)
        return
    if pause.repair_path.exists() and (not args.resume or args.fresh or not args.fix):
        ap.error('an unfinished repair requires resume --fix without --fresh')
    # All logical cores, always — see the same note in find_bad_apples.py.
    # No --jobs flag, no config override.
    args.jobs = runner._resolve_jobs(None)

    target_lock = lock.TargetLock(target_dir)
    try:
        target_lock.acquire()
    except lock.Busy as exc:
        log.action(str(exc), action=Action.ERROR)
        sys.exit(1)

    try:
        log_path = Path(target_dir) / 'edd_loop.log'
        events.rotate_log(log_path)
        log.install_tee(log_path)
        log.reset_ts()
        log.action(f"Config: {Path(args.config).name}", action=Action.INFO)
        log.action(f"Target: {target_dir}", action=Action.INFO)

        if args.fresh:
            if target_dir.exists():
                log.action(f"purging {target_dir} ...", action=Action.PURGE)
                shutil.rmtree(target_dir)
                log.action("target directory removed", action=Action.OK)
            state_path = Path(target_dir) / st.STATE_FILE
            db_path = store.db_path_for_artifact(state_path)
            if db_path.exists():
                s = store.get_store(db_path)
                s.corpus.delete(store.corpus_name_for_state_path(state_path))
        # ── Context (config + state + environment) ──
        ctx = EddContext(cfg, args)
        ctx.pause = pause

        # ── Run the composed EDD flow ──
        sig = run_flow(ctx, edd_mods.edd_flow(ctx))
        if sig == PAUSED:
            pause.acknowledge()
            log.action('EDD paused at a checkpoint — use resume to continue',
                       action=Action.INFO)
            sys.exit(PAUSE_EXIT_CODE)
        if sig == AGENT_FAILED:
            log.action(f"{log.C['red']}EDD loop stopped — agent call "
                       f"failed{log.C['reset']}", action=Action.INFO)
            sys.exit(AGENT_EXIT_CODE)
        if sig == ABORT:
            log.action(f"{log.C['red']}EDD loop aborted{log.C['reset']}",
                       action=Action.INFO)
            sys.exit(1)
        sys.exit(0)
    finally:
        target_lock.release()


if __name__ == '__main__':
    main()
