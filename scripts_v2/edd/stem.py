"""Single-stem iteration block: the block sequence for one WIP stem.

The sequence is visible at a glance — each step is a replaceable block:

    select → mark WIP → reconcile → build+bench → classify
    → apply_status → (PASS: advance | FAIL: fix or advance)
"""
from __future__ import annotations

import shutil
from pathlib import Path

from . import bench
from . import build
from . import decision
from . import fix
from . import log
from . import reconcile
from . import state as st
from .log import C, ts


def run(ctx) -> str:
    """Process one stem. Returns 'exit' | 'continue'."""
    # ── advance limit ──
    if ctx.advance is not None and ctx.n_processed >= ctx.advance:
        print(f"{ts()} --advance={ctx.advance} — processed "
              f"{ctx.n_processed} stems, exiting")
        return 'exit'

    # ── select (judgment block) ──
    key = decision.select_next_stem(ctx.stem_status)
    if key is None:
        return 'exit'
    subdir, fname = key.split('/', 1)
    next_stem = Path(fname).stem
    old_status = ctx.stem_status[key]

    if old_status in (st.STATE_TODO, st.STATE_BUILD):
        ctx.stem_status[key] = st.STATE_WIP
        ctx.fix_attempts[key] = 0
        ctx.save()

    pass_wip = ctx.pass_wip_set()
    n_cpp, n_f = len(pass_wip), len(ctx.stem_status) - len(pass_wip)
    print(f"  {'─' * 56}")
    print(f"  [{st.color_status(ctx.stem_status[key])}] {key} ({n_cpp} cpp, {n_f} f)")

    # ── freshness check + strategy setup ──
    reconcile.check_and_reconcile(ctx)
    if ctx.strategy == 'clean':
        if ctx.build_curr.exists():
            shutil.rmtree(ctx.build_curr)
    elif ctx.use_latest and ctx.build_latest.exists() \
            and not ctx.build_curr.exists():
        print(f"    copying {ctx.build_latest.name} → {ctx.build_curr.name} ...")
        shutil.copytree(str(ctx.build_latest), str(ctx.build_curr), symlinks=True)
    ctx.build_curr.mkdir(parents=True, exist_ok=True)
    ctx.builder._setup_build_dir(ctx.build_curr, cpp_candidates_dir=ctx.cpp_candidates)

    if old_status in (st.STATE_TODO, st.STATE_BUILD):
        (ctx.build_curr / subdir / f'{next_stem}.o').unlink(missing_ok=True)

    # ── build + benchmark (build block) ──
    log.reset_step_ts()
    build_ok, output, fail_details, bench_elapsed = build.build_and_bench(ctx)
    log_path = build.write_stem_log(ctx, key, output)

    # ── classify (judgment block) ──
    bc = bench.parse_bench_counts(output)
    status = decision.classify(build_ok, fail_details, bc)

    ctx.n_processed += 1

    # ── PASS ──
    if status == st.STATE_PASS:
        ctx.stem_status[key] = st.STATE_PASS
        decision.advance_next(ctx.stem_status, ctx.build_curr)
        ctx.save()
        _print_result(ctx, status, bench_elapsed, log_path, fail_details, bc)
        if ctx.use_latest:
            _copy_curr_to_latest(ctx)
        return 'continue'

    # ── FAIL ──
    ctx.stem_status[key] = status
    for ext in ('.cpp', '.h'):
        (ctx.build_curr / subdir / f'{next_stem}{ext}').unlink(missing_ok=True)
    (ctx.build_curr / subdir / f'{next_stem}.o').unlink(missing_ok=True)
    ctx.save()
    _print_result(ctx, status, bench_elapsed, log_path, fail_details, bc)

    if ctx.fix and status in ctx.tuning.fix_trigger_states:
        outcome = fix.run_fix_for_stem(ctx, key, status, fail_details, log_path)
        if outcome == 'giveup':
            print(f"    auto-fix gave up after {ctx.tuning.max_fix_attempts} attempts — "
                  f"{key} stays {st.color_status(status)}")
            decision.advance_next(ctx.stem_status, ctx.build_curr)
            ctx.save()
        elif outcome == 'retry':
            return 'continue'  # stay on this stem next cycle
    else:
        decision.advance_next(ctx.stem_status, ctx.build_curr)
        ctx.save()

    if not ctx.keep_going:
        return 'exit'
    return 'continue'


def _print_result(ctx, status: str, bench_elapsed: float, log_path: Path,
                  fail_details: str, bc: dict) -> None:
    tag = status.lower()
    cnt = bc.get(tag if tag in ('crash', 'timeout', 'diff') else 'p', bc['p'])
    bench_tag = f"{st.color_status(status)}({cnt})" if cnt \
        else st.color_status(status)
    if status == st.STATE_PASS:
        print(f"    {ts()} {C['green']}build OK{C['reset']}")
        print(f"    {ts(step_override=bench_elapsed)} benchmark {bench_tag}")
    elif status == st.STATE_BUILD:
        print(f"    {ts()} {st.color_status(status)}  log: {log_path}")
    else:
        print(f"    {ts()} {C['green']}build OK{C['reset']}")
        print(f"    {ts(step_override=bench_elapsed)} benchmark {bench_tag}  "
              f"diff: {ctx.build_curr / 'results'}/")
    log.reset_step_ts()
    print(f"    {ctx.stats_line()} {fail_details[:40]}")


def _copy_curr_to_latest(ctx) -> None:
    if ctx.build_latest.exists():
        shutil.rmtree(ctx.build_latest)
    shutil.copytree(str(ctx.build_curr), str(ctx.build_latest), symlinks=True)
    print(f"    copied curr → latest")
