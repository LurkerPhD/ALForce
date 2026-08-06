"""Main loop dispatcher: baseline iteration when no WIP exists, single-stem
iteration otherwise.  The loop is a thin scheduler — all logic lives in the
blocks (baseline.py / stem.py).
"""
from __future__ import annotations

import sys

from . import baseline
from . import log
from . import stem
from . import state as st
from .log import ts


def run_edd(ctx) -> None:
    while True:
        log.reset_step_ts()
        if ctx.is_baseline():
            outcome = baseline.run(ctx)
        else:
            outcome = stem.run(ctx)
        if outcome == 'abort':
            print(f"{ts()} {log.C['red']}EDD loop aborted{C['reset']}")
            sys.exit(1)
        if outcome == 'exit':
            break

    n_pass = sum(1 for v in ctx.stem_status.values() if v == st.STATE_PASS)
    n_fail = sum(1 for v in ctx.stem_status.values() if v in st.ALL_FAILS)
    print(f"\n{ts()} EDD loop complete: {st.color_status(st.STATE_PASS)} {n_pass}, "
          f"{n_fail} FAIL, {len(ctx.stem_status)} total")
    if ctx.build_latest.exists():
        print(f"{ts()} Latest: {ctx.build_latest}")
