"""EDD flow modules: setup, baseline iteration, single-stem iteration.

The main EDD loop is a composition of these module names (EDD_FLOW
factory).  ctx is an EddContext; modules only touch the fields they own.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import convert_project  # noqa: F401  (sys.path set by edd/__init__)

from .. import bench
from .. import build
from .. import decision
from .. import f2c as f2c_mod
from .. import log
from .. import reconcile
from .. import state as st
from ..config import PROJECT_ROOT
from ..gitguard import check_critical_clean, git_status_all
from ..log import C, ts
from ..mod import NEXT, RETRY, EXIT, ABORT, register
from ..stem import _copy_curr_to_latest, _print_result  # shared helpers


def is_baseline(ctx) -> str:
    return 'baseline' if ctx.is_baseline() else 'stem'


def stem_result_sig(ctx) -> str:
    return 'pass' if ctx.stem_result == st.STATE_PASS else 'fail'


# ── setup modules ─────────────────────────────────────────────
@register
def edd_git_critical(ctx) -> str:
    critical_dirty = check_critical_clean(PROJECT_ROOT)
    if critical_dirty:
        print(f"{ts()} {C['red']}ERROR:{C['reset']} Uncommitted changes in "
              f"critical paths:")
        for f in critical_dirty[:20]:
            print(f"      {f}")
        if len(critical_dirty) > 20:
            print(f"      ... and {len(critical_dirty) - 20} more")
        return ABORT
    gs = git_status_all(PROJECT_ROOT)
    non_critical = [f for f in gs['all'] if f not in critical_dirty]
    if non_critical:
        print(f"{ts()} {C['yellow']}NOTE:{C['reset']} Non-critical paths have "
              f"uncommitted changes ({len(non_critical)} file(s)) — continuing")
    return NEXT


@register
def edd_prepare(ctx) -> str:
    ctx.clean_log_dir()
    ctx.purge_build_test_dirs()
    return NEXT


@register
def edd_ensure_candidates(ctx) -> str:
    if not ctx.cpp_candidates.exists() \
            or not list(ctx.cpp_candidates.rglob('*.cpp')):
        print(f"{ts()} cpp_candidates not found — auto-running f2c pipeline ...")
        f2c_mod.run(ctx, reset=(not ctx.args.resume), force=False,
                    timeout=7200, explicit=False)
    return NEXT


@register
def edd_load_state(ctx) -> str:
    ctx.stem_status = st.load_state(ctx.state_path)
    if ctx.args.reset:
        n = st.reset_all(ctx.stem_status)
        print(f"{ts()} --reset: all {n} stems → TODO")
    elif ctx.args.retry:
        n = st.reset_retry(ctx.stem_status, ctx.tuning.retry_reset_states)
        print(f"{ts()} --retry: reset {n} stems → TODO")
    all_sources = convert_project.scan_sources(ctx.cfg['source_dirs'])
    stem_to_subdir = convert_project.build_stem_map(
        all_sources, ctx.cfg['source_dirs'])
    for src in all_sources:
        key = f"{stem_to_subdir[src.stem]}/{src.name}"
        ctx.stem_status.setdefault(key, st.STATE_TODO)
    ctx.save()
    print(f"{ts()} EDD — {len(ctx.stem_status)} stems, "
          f"strategy={ctx.strategy}")
    return NEXT


@register
def edd_ensure_origin(ctx) -> str:
    if not bench.ensure_origin(ctx, mode=ctx.args.mode, timeout=1800):
        return ABORT
    return NEXT


# ── baseline iteration ────────────────────────────────────────
@register
def bl_setup(ctx) -> str:
    n_pass = sum(1 for v in ctx.stem_status.values() if v == st.STATE_PASS)
    log.step_header(st.color_status('baseline'))
    print(f"    {ctx.stats_line()} stems")
    log.reset_step_ts()
    print(f"    {C['yellow']}baseline build → purging {ctx.build_curr}{C['reset']}")
    if ctx.build_curr.exists():
        shutil.rmtree(ctx.build_curr)
    reconcile.check_and_reconcile(ctx)
    ctx.build_curr.mkdir(parents=True, exist_ok=True)
    ctx.builder._setup_build_dir(ctx.build_curr,
                                 cpp_candidates_dir=ctx.cpp_candidates)
    ctx.bl_n_pass = n_pass
    return NEXT


@register
def bl_build_bench(ctx) -> str:
    if ctx.bl_n_pass == 0:
        ctx.bl_ok, fort_out = ctx.builder._build_fort(
            ctx.build_curr, ctx.args.jobs, ctx.fflags, clean=True)
        if ctx.bl_ok:
            exe = ctx.build_curr / 'bin' / ctx.builder.BINARY_NAME
            bench_out, _ = bench.run_benchmark_suite(exe, timeout=120,
                                                     cfg=ctx.cfg,
                                                     origin_dir=ctx.origin_dir)
            ctx.bl_output = fort_out + '\n' + bench_out
        else:
            ctx.bl_output = fort_out
    else:
        ctx.bl_ok, ctx.bl_output, _f, _b = build.build_and_bench(ctx)
    log.write_log(ctx.log_dir / 'baseline.log', ctx.bl_output)
    return NEXT


@register
def bl_classify(ctx) -> str:
    bc = bench.parse_bench_counts(ctx.bl_output)
    ctx.bl_bc = bc
    if not ctx.bl_ok:
        ctx.bl_status = st.STATE_BUILD
    elif bc['crash'] > 0:
        ctx.bl_status = st.STATE_CRASHED
    elif bc['timeout'] > 0:
        ctx.bl_status = st.STATE_TIMEOUT
    elif bc['diff'] > 0:
        ctx.bl_status = st.STATE_DIFF
    else:
        ctx.bl_status = st.STATE_PASS
    tag = ctx.bl_status.lower()
    cnt = bc.get(tag if tag in ('crash', 'timeout', 'diff') else 'p', bc['p'])
    bench_tag = f"{st.color_status(ctx.bl_status)}({cnt})" if cnt \
        else st.color_status(ctx.bl_status)
    print(f"    {ts()} baseline {st.color_status(ctx.bl_status)}")
    if ctx.bl_status != st.STATE_BUILD:
        print(f"    {ts()} benchmark {bench_tag}")
    print(f"    {ts()} log: {ctx.log_dir / 'baseline.log'}")
    return NEXT


@register
def bl_apply(ctx) -> str:
    status = ctx.bl_status
    if status != st.STATE_PASS:
        if ctx.fix and ctx.bl_n_pass > 0 \
                and status in ctx.tuning.fix_trigger_states:
            fail_lines = [l.strip() for l in ctx.bl_output.splitlines()
                          if l.strip().startswith(
                              (st.STATE_CRASHED, st.STATE_TIMEOUT,
                               st.STATE_SLOW, 'FAIL '))]
            ctx.fail_details = '; '.join(fail_lines) if fail_lines else status
            ctx.fail_status = status
            ctx.key = st.BASELINE_KEY
            ctx.stem = 'baseline'
            ctx.log_path = ctx.log_dir / 'baseline.log'
            ctx.baseline = True
            print(f"    {ts()} baseline {st.color_status(status)} — "
                  f"auto-fixing via build/benchmark log analysis")
            sig = _run_fix(ctx)
            if ctx.fix_outcome == 'giveup':
                print(f"    {ts()} {C['red']}Baseline "
                      f"{st.color_status(status)} — auto-fix gave up — "
                      f"aborting{C['reset']}")
                return ABORT
            ctx.stem_status.pop(st.BASELINE_KEY, None)
            ctx.save()
            print(f"    {ts()} fix flow {ctx.fix_outcome} — re-running baseline")
            return NEXT  # loop re-runs the baseline iteration
        print(f"    {ts()} {C['red']}Baseline {st.color_status(status)} — "
              f"aborting{C['reset']}")
        return ABORT

    # baseline PASS
    if ctx.advance == 0:
        print(f"{ts()} --advance=0 — baseline done, exiting")
        return EXIT
    if not decision.advance_next(ctx.stem_status, ctx.build_curr):
        print(f"{ts()} All stems processed — exiting")
        ctx.save()
        return EXIT
    ctx.save()
    if ctx.use_latest:
        _copy_curr_to_latest(ctx)
    return NEXT


def _run_fix(ctx) -> str:
    """Execute the fix sub-flow for the failing stem; sets ctx.fix_outcome."""
    from ..modules.gap_mods import fix_flow
    from ..mod import run_flow
    ctx.fix_outcome = 'retry'
    sig = run_flow(ctx, fix_flow(ctx))
    if sig in (ABORT,):
        ctx.fix_outcome = 'giveup'
    return sig


# ── single-stem iteration ─────────────────────────────────────
@register
def stem_select(ctx) -> str:
    if ctx.advance is not None and ctx.n_processed >= ctx.advance:
        print(f"{ts()} --advance={ctx.advance} — processed "
              f"{ctx.n_processed} stems, exiting")
        return EXIT
    key = decision.select_next_stem(ctx.stem_status)
    if key is None:
        return EXIT
    ctx.key = key
    ctx.stem = Path(key.split('/', 1)[1]).stem
    ctx.baseline = False
    return NEXT


@register
def stem_mark_wip(ctx) -> str:
    old = ctx.stem_status[ctx.key]
    ctx.stem_fresh_wip = old in (st.STATE_TODO, st.STATE_BUILD)
    if ctx.stem_fresh_wip:
        ctx.stem_status[ctx.key] = st.STATE_WIP
        ctx.fix_attempts[ctx.key] = 0
        ctx.save()
    pass_wip = ctx.pass_wip_set()
    n_cpp, n_f = len(pass_wip), len(ctx.stem_status) - len(pass_wip)
    print(f"  {'─' * 56}")
    print(f"  [{st.color_status(ctx.stem_status[ctx.key])}] {ctx.key} "
          f"({n_cpp} cpp, {n_f} f)")
    return NEXT


@register
def stem_reconcile_setup(ctx) -> str:
    reconcile.check_and_reconcile(ctx)
    if ctx.strategy == 'clean':
        if ctx.build_curr.exists():
            shutil.rmtree(ctx.build_curr)
    elif ctx.use_latest and ctx.build_latest.exists() \
            and not ctx.build_curr.exists():
        print(f"    copying {ctx.build_latest.name} → {ctx.build_curr.name} ...")
        shutil.copytree(str(ctx.build_latest), str(ctx.build_curr),
                        symlinks=True)
    ctx.build_curr.mkdir(parents=True, exist_ok=True)
    ctx.builder._setup_build_dir(ctx.build_curr,
                                 cpp_candidates_dir=ctx.cpp_candidates)
    if getattr(ctx, 'stem_fresh_wip', False):
        subdir = ctx.key.split('/', 1)[0]
        (ctx.build_curr / subdir / f'{ctx.stem}.o').unlink(missing_ok=True)
    return NEXT


@register
def stem_build_bench(ctx) -> str:
    log.reset_step_ts()
    ctx.build_ok, ctx.output, ctx.fail_details, ctx.bench_elapsed = \
        build.build_and_bench(ctx)
    ctx.log_path = build.write_stem_log(ctx, ctx.key, ctx.output)
    ctx.n_processed += 1
    return NEXT


@register
def stem_classify(ctx) -> str:
    bc = bench.parse_bench_counts(ctx.output)
    ctx.stem_result = decision.classify(ctx.build_ok, ctx.fail_details, bc)
    _print_result(ctx, ctx.stem_result, ctx.bench_elapsed, ctx.log_path,
                  ctx.fail_details, bc)
    return NEXT


@register
def stem_apply_pass(ctx) -> str:
    ctx.stem_status[ctx.key] = st.STATE_PASS
    decision.advance_next(ctx.stem_status, ctx.build_curr)
    ctx.save()
    print(f"    {ctx.stats_line()}")  # stats after landing
    if ctx.use_latest:
        _copy_curr_to_latest(ctx)
    return NEXT


@register
def stem_apply_fail(ctx) -> str:
    """FAIL landing + fallback cleanup + optional fix sub-flow."""
    subdir = ctx.key.split('/', 1)[0]
    ctx.stem_status[ctx.key] = ctx.stem_result
    for ext in ('.cpp', '.h'):
        (ctx.build_curr / subdir / f'{ctx.stem}{ext}').unlink(missing_ok=True)
    (ctx.build_curr / subdir / f'{ctx.stem}.o').unlink(missing_ok=True)
    ctx.save()
    ctx.stem_retry = False
    status = ctx.stem_result
    print(f"    {ctx.stats_line()} {ctx.fail_details[:40]}")  # stats after landing
    if ctx.fix and status in ctx.tuning.fix_trigger_states:
        ctx.fail_status = status
        _run_fix(ctx)
        if ctx.fix_outcome == 'giveup':
            print(f"    {ctx.key} stays {st.color_status(status)}")
            decision.advance_next(ctx.stem_status, ctx.build_curr)
            ctx.save()
        elif ctx.fix_outcome == 'retry':
            ctx.stem_retry = True  # outer loop re-runs this stem
        # 'done' → stem kept WIP, outer loop re-runs it
    else:
        decision.advance_next(ctx.stem_status, ctx.build_curr)
        ctx.save()
    return NEXT


@register
def stem_exit_check(ctx) -> str:
    """After a normal stem iteration: -k keeps going; fix retry always
    continues (bounded by fix_attempts); otherwise stop after this stem."""
    if getattr(ctx, 'stem_retry', False):
        return NEXT
    return NEXT if ctx.keep_going else EXIT


@register
def edd_summary(ctx) -> str:
    n_pass = sum(1 for v in ctx.stem_status.values() if v == st.STATE_PASS)
    n_fail = sum(1 for v in ctx.stem_status.values() if v in st.ALL_FAILS)
    print(f"\n{ts()} EDD loop complete: {st.color_status(st.STATE_PASS)} "
          f"{n_pass}, {n_fail} FAIL, {len(ctx.stem_status)} total")
    if ctx.build_latest.exists():
        print(f"{ts()} Latest: {ctx.build_latest}")
    return NEXT


# ── flow factory ──────────────────────────────────────────────
def edd_flow(ctx) -> list:
    """Main EDD flow: setup → baseline/stem iteration loop → summary."""
    return [
        'edd_git_critical',
        'edd_prepare',
        'edd_ensure_candidates',
        'edd_load_state',
        'edd_ensure_origin',
        {'loop': 'edd_loop',
         'cond': lambda c: True,
         'body': [
             {'branch': 'main_branch',
              'selector': is_baseline,
              'cases': {
                  'baseline': ['bl_setup', 'bl_build_bench', 'bl_classify',
                               'bl_apply'],
                  'stem': ['stem_select', 'stem_mark_wip',
                           'stem_reconcile_setup', 'stem_build_bench',
                           'stem_classify',
                           {'branch': 'stem_result',
                            'selector': stem_result_sig,
                            'cases': {'pass': ['stem_apply_pass'],
                                      'fail': ['stem_apply_fail']}},
                           'stem_exit_check'],
              }},
         ]},
        'edd_summary',
    ]
