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


def _copy_curr_to_latest(ctx) -> None:
    if ctx.build_latest.exists():
        shutil.rmtree(ctx.build_latest)
    shutil.copytree(str(ctx.build_curr), str(ctx.build_latest), symlinks=True)
    print(f"    copied curr → latest")
