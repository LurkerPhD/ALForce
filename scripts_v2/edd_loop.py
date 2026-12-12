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
import shutil
import sys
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
    args = ap.parse_args()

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
