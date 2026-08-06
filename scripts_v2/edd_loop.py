#!/usr/bin/env python3
"""scripts_v2/edd_loop.py — EDD incremental replacement engine (v2).

CLI-compatible with v1 scripts/edd_loop.py; the implementation is split
into blocks (edd/ package) with a single clear main flow.

Usage:
  python3 scripts_v2/edd_loop.py -c f2c_nastran95.json [--reset|--resume|--retry]
                                 [--fix] [-k] [-s clean|overwrite|rotate]
                                 [--advance N] [-j N] [-m debug|release]
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts' / 'util'))

from agent_runner import list_agent_names  # noqa: E402

from edd import bench, config, f2c, log, state as st  # noqa: E402
from edd import gitguard  # noqa: E402
from edd.config import PROJECT_ROOT  # noqa: E402
from edd.context import EddContext  # noqa: E402
from edd.loop import run_edd  # noqa: E402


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
                    help='Auto-fix failures on FAIL/DIFF/TIMEOUT')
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
    if 'jobs' in cfg:
        args.jobs = cfg['jobs']

    log.install_tee(Path(target_dir) / 'edd_loop.log')
    log.reset_ts()
    print(f"{log.ts()} Config: {Path(args.config).name}")
    print(f"{log.ts()} Target: {target_dir}")

    if args.fresh:
        if target_dir.exists():
            print(f"{log.ts()} {log.C['red']}--fresh:{log.C['reset']} wiping "
                  f"{target_dir} ...")
            shutil.rmtree(target_dir)
            print(f"{log.ts()} {log.C['green']}--fresh:{log.C['reset']} "
                  f"target directory removed")
    if args.retry:
        args.resume = True

    # ── Context: config + state + environment (one-time) ──
    ctx = EddContext(cfg, args)

    # ── ② git guard: critical paths must be clean ──
    critical_dirty = gitguard.check_critical_clean(PROJECT_ROOT)
    if critical_dirty:
        print(f"{log.ts()} {log.C['red']}ERROR:{log.C['reset']} Uncommitted "
              f"changes in critical paths:")
        for f in critical_dirty[:20]:
            print(f"      {f}")
        if len(critical_dirty) > 20:
            print(f"      ... and {len(critical_dirty) - 20} more")
        sys.exit(1)
    gs = gitguard.git_status_all(PROJECT_ROOT)
    non_critical = [f for f in gs['all'] if f not in critical_dirty]
    if non_critical:
        print(f"{log.ts()} {log.C['yellow']}NOTE:{log.C['reset']} Non-critical "
              f"paths have uncommitted changes ({len(non_critical)} file(s)) — continuing")

    # ── prepare: clean logs + stale build_test dirs ──
    ctx.clean_log_dir()
    ctx.purge_build_test_dirs()

    # ── ③ cpp_candidates missing → auto-convert ──
    if not ctx.cpp_candidates.exists() \
            or not list(ctx.cpp_candidates.rglob('*.cpp')):
        print(f"{log.ts()} cpp_candidates not found — auto-running f2c pipeline ...")
        f2c.run(ctx, reset=(not args.resume), force=False, timeout=7200,
                explicit=False)

    # ── load state (reset/retry semantics) ──
    ctx.stem_status = st.load_state(ctx.state_path)
    if args.reset:
        n = st.reset_all(ctx.stem_status)
        print(f"{log.ts()} --reset: all {n} stems → TODO")
    elif args.retry:
        n = st.reset_retry(ctx.stem_status, ctx.tuning.retry_reset_states)
        print(f"{log.ts()} --retry: reset {n} stems → TODO")

    import convert_project
    all_sources = convert_project.scan_sources(cfg['source_dirs'])
    stem_to_subdir = convert_project.build_stem_map(all_sources, cfg['source_dirs'])
    for src in all_sources:
        key = f"{stem_to_subdir[src.stem]}/{src.name}"
        ctx.stem_status.setdefault(key, st.STATE_TODO)
    ctx.save()

    # ── ④ origin golden ──
    if not bench.ensure_origin(ctx, mode=args.mode, timeout=1800):
        sys.exit(1)

    print(f"{log.ts()} EDD loop — {len(ctx.stem_status)} stems, strategy={args.strategy}")
    print(f"{log.ts()} curr={ctx.build_curr}"
          + (f", latest={ctx.build_latest}" if ctx.use_latest else ""))

    # ── ⑤ main loop ──
    run_edd(ctx)


if __name__ == '__main__':
    main()
