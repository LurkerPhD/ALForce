#!/usr/bin/env python3
"""scripts_v2/edd_loop.py — EDD incremental replacement engine (v2).

The main flow (EDD_FLOW) is a composition of atomic modules: setup →
baseline/stem iteration loop → summary.  CLI-compatible with v1.

Usage:
  python3 scripts_v2/edd_loop.py -c f2c_nastran95.json [--reset|--resume|--retry]
                                 [--fix] [-k] [-s clean|overwrite|rotate]
                                 [--advance N] [-j N] [-m debug|release]
"""


import argparse
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts_v2' / 'util'))

from agent_runner import list_agent_names  # noqa: E402

from edd import config, log  # noqa: E402
from edd.log import Action  # noqa: E402
from edd.context import EddContext  # noqa: E402
from edd.mod import ABORT, run_flow  # noqa: E402
from edd.modules import edd_mods  # noqa: E402 (registers all modules)


def main() -> None:
    ap = argparse.ArgumentParser(
        description='edd-loop v2 — 1-by-1 Incremental Replacement Engine')
    ap.add_argument('--config', '-c', default='f2c_nastran95.json',
                    help='Path to project JSON config')
    ap.add_argument('--fresh', action='store_true',
                    help='Wipe target directory clean before starting')
    ap.add_argument('--reset', action='store_true',
                    help='Reset ALL stems to TODO before starting')
    ap.add_argument('--resume', action='store_true',
                    help='Resume from saved state')
    ap.add_argument('--retry', action='store_true',
                    help='Reset non-PASS to TODO then resume. Implies --resume.')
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
    ap.add_argument('--jobs', '-j', type=int, default=os.cpu_count(),
                    help=f'Parallel jobs (default: {os.cpu_count()})')
    ap.add_argument('--mode', '-m', choices=['debug', 'release'], default='debug',
                    help='Build mode')
    ap.add_argument('--advance', type=int, default=None,
                    help='Number of stems to process (-1 = unlimited)')
    args = ap.parse_args()

    cfg = config.load_config(Path(args.config))
    target_dir = cfg['target_dir']
    if cfg.get('jobs'):
        # A null/missing jobs leaves the CLI default (all logical cores) —
        # the "force highest core count" policy.  Only an explicit positive
        # value pins the parallelism.
        args.jobs = cfg['jobs']

    log.install_tee(Path(target_dir) / 'edd_loop.log')
    log.reset_ts()
    log.action(f"Config: {Path(args.config).name}", action=Action.INFO)
    log.action(f"Target: {target_dir}", action=Action.INFO)

    if args.fresh:
        if target_dir.exists():
            log.action(f"wiping {target_dir} ...", action=Action.ERROR)
            shutil.rmtree(target_dir)
            log.action(f"target directory removed", action=Action.OK)
    if args.retry:
        args.resume = True

    # ── Context (config + state + environment) ──
    ctx = EddContext(cfg, args)

    # ── Run the composed EDD flow ──
    sig = run_flow(ctx, edd_mods.edd_flow(ctx))
    if sig == ABORT:
        log.action(f"{log.C['red']}EDD loop aborted{log.C['reset']}",
                   action=Action.INFO)
        sys.exit(1)
    sys.exit(0)


if __name__ == '__main__':
    main()
