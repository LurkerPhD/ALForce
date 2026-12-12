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
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts_v2' / 'util'))

from edd import config, events, runner  # noqa: E402
from alcorpora.verify import log  # noqa: E402
from alcorpora.verify.log import Action  # noqa: E402
from edd.context import EddContext  # noqa: E402
from edd.mod import (ABORT, AGENT_FAILED, AGENT_EXIT_CODE,  # noqa: E402
                     run_flow)
from edd.modules import bisect_mods  # noqa: E402 (registers all modules)
from agent_runner import list_agent_names  # noqa: E402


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
    args = ap.parse_args()

    cfg = config.load_config(Path(args.config))
    # Parallelism is a policy, not a knob: every build task takes all
    # logical cores.  There is no --jobs flag and no config override, so no
    # caller can quietly pin this to 1 (which `cfg['jobs'] or 1` did for
    # every config shipping a null "jobs" — the normal spelling — and made
    # the LAPACK origin build run one f951 at a time on a 24-core box).
    # Parallelism across tests is the flow's build (ninja -j), not a knob.
    args.jobs = runner._resolve_jobs(None)
    log_path = Path(cfg['target_dir']) / 'find_bad_apples.log'
    events.rotate_log(log_path)
    log.install_tee(log_path)
    log.reset_ts()
    log.action(f"Config: {Path(args.config).name}", action=Action.INFO)

    ctx = EddContext(cfg, args)
    sig = run_flow(ctx, bisect_mods.bisect_flow(ctx))
    if sig == AGENT_FAILED:
        log.action(f"{log.C['red']}bisect stopped — agent call "
                   f"failed{log.C['reset']}", action=Action.INFO)
        sys.exit(AGENT_EXIT_CODE)
    sys.exit(1 if sig == ABORT else 0)


if __name__ == '__main__':
    main()
