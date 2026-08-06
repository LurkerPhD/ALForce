"""Baseline iteration block: full clean build + benchmark when no WIP stem
exists.  Any baseline failure aborts the loop (the PASS set must stay
usable); with --fix and an existing PASS set, the fix flow runs against the
virtual baseline key and the baseline is re-run.
"""
from __future__ import annotations

import shutil

from . import bench
from . import build
from . import decision
from . import fix
from . import log
from . import reconcile
from . import state as st
from .log import C, ts


def run(ctx) -> str:
    """One baseline iteration. Returns 'exit' | 'continue' | 'abort'."""
    n_pass = sum(1 for v in ctx.stem_status.values() if v == st.STATE_PASS)
    n_f2c_fail = sum(1 for v in ctx.stem_status.values()
                     if v == st.STATE_F2C_FAIL)
    log.step_header(st.color_status('baseline'))
    print(f"    {ctx.stats_line()} stems")
    log.reset_step_ts()
    print(f"    {C['yellow']}baseline build → purging {ctx.build_curr}{C['reset']}")
    if ctx.build_curr.exists():
        shutil.rmtree(ctx.build_curr)

    reconcile.check_and_reconcile(ctx)
    ctx.build_curr.mkdir(parents=True, exist_ok=True)
    ctx.builder._setup_build_dir(ctx.build_curr, cpp_candidates_dir=ctx.cpp_candidates)

    # ── build + benchmark ──
    if n_pass == 0:
        # Pure Fortran baseline — compare against the generated origin,
        # NOT the project's bundled goldens.
        ok, fort_out = ctx.builder._build_fort(ctx.build_curr, ctx.args.jobs,
                                               ctx.fflags, clean=True)
        if ok:
            exe = ctx.build_curr / 'bin' / ctx.builder.BINARY_NAME
            bench_out, _ = bench.run_benchmark_suite(exe, timeout=120,
                                                     cfg=ctx.cfg,
                                                     origin_dir=ctx.origin_dir)
            output = fort_out + '\n' + bench_out
        else:
            output = fort_out
    else:
        ok, output, _fails, _b = build.build_and_bench(ctx)
    log.write_log(ctx.log_dir / 'baseline.log', output)

    # ── classify ──
    bc = bench.parse_bench_counts(output)
    if not ok:
        status = st.STATE_BUILD
    elif bc['crash'] > 0:
        status = st.STATE_CRASHED
    elif bc['timeout'] > 0:
        status = st.STATE_TIMEOUT
    elif bc['diff'] > 0:
        status = st.STATE_DIFF
    else:
        status = st.STATE_PASS

    tag = status.lower()
    cnt = bc.get(tag if tag in ('crash', 'timeout', 'diff') else 'p', bc['p'])
    bench_tag = f"{st.color_status(status)}({cnt})" if cnt \
        else st.color_status(status)
    print(f"    {ts()} baseline {st.color_status(status)}")
    if status != st.STATE_BUILD:
        print(f"    {ts()} benchmark {bench_tag}")
    print(f"    {ts()} log: {ctx.log_dir / 'baseline.log'}")

    # ── baseline failure: fix (only with PASS stems) or abort ──
    if status != st.STATE_PASS:
        if ctx.fix and n_pass > 0 and status in ctx.tuning.fix_trigger_states:
            fail_lines = [l.strip() for l in output.splitlines()
                          if l.strip().startswith(
                              (st.STATE_CRASHED, st.STATE_TIMEOUT, st.STATE_SLOW,
                               'FAIL '))]
            fail_details = '; '.join(fail_lines) if fail_lines else status
            print(f"    {ts()} baseline {st.color_status(status)} — "
                  f"auto-fixing via build/benchmark log analysis")
            outcome = fix.run_fix_for_stem(
                ctx, st.BASELINE_KEY, status, fail_details,
                ctx.log_dir / 'baseline.log', baseline=True)
            if outcome == 'giveup':
                print(f"    {ts()} {C['red']}Baseline {st.color_status(status)} — "
                      f"auto-fix gave up after {ctx.tuning.max_fix_attempts} "
                      f"attempts — aborting{C['reset']}")
                return 'abort'
            ctx.stem_status.pop(st.BASELINE_KEY, None)
            ctx.save()
            print(f"    {ts()} fix flow {outcome} — re-running baseline")
            return 'continue'
        print(f"    {ts()} {C['red']}Baseline {st.color_status(status)} — aborting{C['reset']}")
        return 'abort'

    # ── baseline PASS ──
    if ctx.advance == 0:
        print(f"{ts()} --advance=0 — baseline done, exiting")
        return 'exit'
    if not decision.advance_next(ctx.stem_status, ctx.build_curr):
        print(f"{ts()} All stems processed — exiting")
        ctx.save()
        return 'exit'
    ctx.save()
    if ctx.use_latest:
        if ctx.build_latest.exists():
            shutil.rmtree(ctx.build_latest)
        shutil.copytree(str(ctx.build_curr), str(ctx.build_latest), symlinks=True)
        print(f"    copied curr → latest")
    return 'continue'
