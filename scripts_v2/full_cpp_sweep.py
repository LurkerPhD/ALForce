#!/usr/bin/env python3
"""scripts_v2/full_cpp_sweep.py — full-C++ build sweep (independent of edd_loop).

Force every stem to C++ (all PASS), build the whole tree, and repair
compile errors one root cause at a time.  Each build failure is triaged
by the error-to-test baseline agent (extracts a minimal gap test, commits
it, then tdd_loop clears todo_v2.yml), after which the sweep rebuilds.
Loops until the pure-C++ build succeeds or the iteration budget runs out.
Only COMPILE failures are fixed here — benchmark DIFF/TIMEOUT etc. are
out of scope (they belong to the per-stem EDD flow).

This flow used to live inside edd_loop's baseline auto-fix; it is now a
standalone script so the EDD baseline is a pure status confirmation.

Usage:
  python3 scripts_v2/full_cpp_sweep.py [-c CONFIG] [--all-pass]
      [--build-dir DIR] [--max-iterations N] [--agent P] [-j N]
      [-m debug|release]

--all-pass temporarily sets every stem to PASS in f2c_state.json (the
  original state is backed up to <target>/f2c_state.sweep_backup.json;
  restore it afterwards or let edd_loop --reset regenerate).
"""


import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts_v2' / 'util'))

from agent_runner import list_agent_names  # noqa: E402

from edd import config, log, state as st  # noqa: E402
from edd.context import EddContext  # noqa: E402
from edd.mod import ABORT, run_flow  # noqa: E402
from edd.modules import error_to_test_mods  # noqa: E402 (registers fix_flow modules)

BACKUP_SUFFIX = 'f2c_state.sweep_backup.json'


def _load_or_init_state(ctx) -> dict[str, str]:
    stem_status = st.load_state(ctx.state_path)
    if not stem_status:
        log.warn("f2c_state.json missing — nothing to sweep")
    return stem_status


def _set_all_pass(ctx) -> dict[str, str]:
    """Back up the current state and force every stem to PASS."""
    if ctx.state_path.exists():
        backup = ctx.target_dir / BACKUP_SUFFIX
        shutil.copy2(ctx.state_path, backup)
        log.info(f"backed up state → {backup}")
    stem_status = st.load_state(ctx.state_path) or {}
    for k in stem_status:
        stem_status[k] = st.STATE_PASS
    st.save_state(ctx.state_path, stem_status)
    return stem_status


def _build_all_cpp(ctx, stem_status: dict[str, str]) -> tuple[bool, str]:
    """Build every stem from its .cpp (PASS+WIP == the whole tree)."""
    state = {'stem_status': stem_status}
    ok, output = ctx.builder._build_mixed(
        ctx.build_curr, state, ctx.args.jobs, ctx.fflags, ctx.cxxflags,
        clean=False, incremental=ctx.incr,
        cpp_candidates_dir=ctx.cpp_candidates)
    return ok, output


def _run_baseline_fix(ctx, build_output: str) -> str:
    """Triage one build failure via the error-to-test baseline flow.

    Sets the baseline context the fix_flow modules expect (virtual
    BASELINE_KEY, baseline=True → error_to_test_baseline template), runs
    the flow (extract gap test → commit → tdd_loop clears todo → reconvert
    → keep WIP), and returns the fix outcome ('done'/'retry'/'giveup').
    """
    from edd.modules.error_to_test_mods import fix_flow
    ctx.log_dir.mkdir(parents=True, exist_ok=True)
    ctx.log_path = ctx.log_dir / 'baseline.log'
    log.write_log(ctx.log_path, build_output)

    ctx.baseline = True
    ctx.key = st.BASELINE_KEY
    ctx.stem = 'baseline'
    ctx.fail_status = st.STATE_BUILD
    # First compile-error lines are the triage summary (file:line:col).
    err_lines = [l.strip() for l in build_output.splitlines()
                 if ': error:' in l or 'error:' in l]
    ctx.fail_details = '; '.join(err_lines[:10]) if err_lines \
        else st.STATE_BUILD
    # Per-attempt budget: each sweep round is an independent fix attempt.
    ctx.fix_attempts[st.BASELINE_KEY] = 0
    ctx.fix_outcome = 'retry'
    sig = run_flow(ctx, fix_flow(ctx))
    # The virtual baseline key must never persist into f2c_state.json.
    ctx.stem_status.pop(st.BASELINE_KEY, None)
    ctx.save()
    if sig == ABORT:
        ctx.fix_outcome = 'giveup'
    return ctx.fix_outcome


def main() -> int:
    ap = argparse.ArgumentParser(
        description='full-cpp sweep v2 — all-stems-C++ build + compile-error repair')
    ap.add_argument('--config', '-c', default='f2c_nastran95.json',
                    help='Path to project JSON config')
    ap.add_argument('--all-pass', action='store_true',
                    help='Temporarily set every stem to PASS (backup first)')
    ap.add_argument('--build-dir', default=None,
                    help='Build dir (default: <target>/curr)')
    ap.add_argument('--max-iterations', type=int, default=50,
                    help='Max build→fix rounds (default 50)')
    agent_choices = list_agent_names()
    ap.add_argument('--agent', default=agent_choices[0], choices=agent_choices,
                    help='Agent profile name (default: config.json first profile)')
    ap.add_argument('--jobs', '-j', type=int, default=16,
                    help=f'Parallel jobs (default: 16)')
    ap.add_argument('--mode', '-m', choices=['debug', 'release'], default='debug',
                    help='Build mode')
    args = ap.parse_args()

    cfg = config.load_config(Path(args.config))
    if 'jobs' in cfg:
        args.jobs = cfg['jobs']

    log.install_tee(Path(cfg['target_dir']) / 'full_cpp_sweep.log')
    log.reset_ts()
    log.info(f"Config: {Path(args.config).name}")
    log.info(f"Target: {cfg['target_dir']}")

    ctx = EddContext(cfg, args)
    if args.build_dir:
        ctx.build_curr = Path(args.build_dir)
        ctx.build_curr.mkdir(parents=True, exist_ok=True)
        ctx.use_latest = False

    stem_status = _set_all_pass(ctx) if args.all_pass \
        else _load_or_init_state(ctx)
    if not stem_status:
        log.error("no stems to sweep (empty f2c_state.json)")
        return 1
    ctx.stem_status = dict(stem_status)

    for i in range(1, args.max_iterations + 1):
        log.raw(f"\n{'=' * 60}")
        log.raw(f"{log.ts()} sweep round {i}/{args.max_iterations} — "
                f"building {len(ctx.stem_status)} stems as C++")
        ok, output = _build_all_cpp(ctx, ctx.stem_status)
        if ok:
            log.ok(f"pure-C++ build SUCCEEDED after {i} round(s)")
            return 0
        log.fail(f"build failed — triaging compile errors (round {i})")
        outcome = _run_baseline_fix(ctx, output)
        if outcome == 'giveup':
            log.fail("fix flow gave up — aborting sweep")
            return 1
        log.info(f"fix outcome {outcome} — rebuilding ...")

    log.fail(f"iteration budget ({args.max_iterations}) exhausted")
    return 1


if __name__ == '__main__':
    sys.exit(main())
