"""Single-stem iteration block: the block sequence for one WIP stem.

The sequence is visible at a glance — each step is a replaceable block:

    select → mark WIP → reconcile → build+bench → classify
    → apply_status → (PASS: advance | FAIL: fix or advance)
"""


import shutil
from pathlib import Path





from alcorpora.verify import log

from . import state as st
from alcorpora.verify.log import Action, C, ts


def _print_result(ctx, status: str, bench_elapsed: float, log_path: Path,
                  fail_details: str, bc: dict) -> None:
    bench_tag = bc.format(status)
    if status == st.STATE_PASS:
        log.action("build OK", action=Action.OK)
        log.raw(f"    {ts(step_override=bench_elapsed)} benchmark {bench_tag}")
    elif status == st.STATE_BUILD:
        log.action(f"{st.color_status(status)}  log: {log_path}",
                   action=Action.INFO)
    else:
        log.action("build OK", action=Action.OK)
        log.raw(f"    {ts(step_override=bench_elapsed)} benchmark {bench_tag}  "
              f"diff: {ctx.build_curr / 'results'}/")
    log.action(f"验证结论: {st.color_status(status)} — {ctx.key}",
               action=Action.VERIFY)
    log.reset_step_ts()


def _copy_curr_to_latest(ctx) -> None:
    if ctx.build_latest.exists():
        shutil.rmtree(ctx.build_latest)
    shutil.copytree(str(ctx.build_curr), str(ctx.build_latest), symlinks=True)
    log.action("curr → latest 已同步", action=Action.BUILD)
