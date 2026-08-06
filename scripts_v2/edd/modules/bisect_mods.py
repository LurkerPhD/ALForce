"""BFS-bisect flow modules (find_bad_apples): quickly locate which stems'
.cpp files break a large converted set.

Intuition (same as v1): start with suspect = all PASS stems; split into
batches; build + benchmark each batch as the PASS set; passing batches
join `clean`, failing batches stay suspect (single-stem failing batch =
a bad apple).  Checkpoint per batch so the run can resume.

Unlike v1, the temporary PASS set lives in memory (ctx.stem_status) —
f2c_state.json is never touched.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .. import build
from .. import bench
from .. import state as st
from ..log import C, ts
from ..mod import NEXT, RETRY, EXIT, ABORT, register

CKPT_NAME = 'bisect_ckpt.json'


def bisect_has_suspect(ctx) -> bool:
    return bool(getattr(ctx, 'suspect', []))


def bisect_has_batch(ctx) -> bool:
    return bool(getattr(ctx, 'batch_queue', []))


# ── modules ───────────────────────────────────────────────────
@register
def bisect_prepare(ctx) -> str:
    """Build the full stem set (scan sources), then the initial suspect set
    from f2c_state.json PASS stems or --suspect; checkpoint resume when
    --resume given."""
    import convert_project
    all_sources = convert_project.scan_sources(ctx.cfg['source_dirs'])
    stem_to_subdir = convert_project.build_stem_map(
        all_sources, ctx.cfg['source_dirs'])
    for src in all_sources:
        ctx.stem_status.setdefault(f"{stem_to_subdir[src.stem]}/{src.name}",
                                   st.STATE_TODO)
    if getattr(ctx.args, 'resume', False):
        ckpt = ctx.target_dir / CKPT_NAME
        if ckpt.exists():
            data = json.loads(ckpt.read_text())
            ctx.clean = set(data['clean'])
            ctx.suspect = list(data['suspect'])
            ctx.bad = set(data['bad'])
            print(f"{ts()} resumed: clean={len(ctx.clean)}, "
                  f"suspect={len(ctx.suspect)}, bad={len(ctx.bad)}")
            return NEXT
    if getattr(ctx.args, 'suspect', None):
        ctx.suspect = [k for k in ctx.args.suspect if k in ctx.stem_status]
        missing = [k for k in ctx.args.suspect if k not in ctx.stem_status]
        if missing:
            print(f"{ts()} {C['yellow']}WARN:{C['reset']} unknown suspect "
                  f"keys: {missing}")
    else:
        ctx.suspect = [k for k, v in ctx.stem_status.items()
                       if v == st.STATE_PASS]
    ctx.clean = set()
    ctx.bad = set()
    print(f"{ts()} BFS bisect: {len(ctx.suspect)} suspect stems, "
          f"{getattr(ctx.args, 'batches', 4)} batches per level")
    return NEXT


@register
def bisect_split(ctx) -> str:
    """Split suspect into contiguous batches."""
    n_batches = max(1, getattr(ctx.args, 'batches', 4))
    suspect = ctx.suspect
    size = max(1, (len(suspect) + n_batches - 1) // n_batches)
    ctx.batches = [suspect[i:i + size] for i in range(0, len(suspect), size)]
    ctx.batch_queue = list(range(len(ctx.batches)))
    print(f"{ts()} level: {len(suspect)} suspect → {len(ctx.batches)} batches "
          f"(size ≤ {size})")
    return NEXT


@register
def bisect_batch_build(ctx) -> str:
    """Build + benchmark one batch as the temporary PASS set (in-memory)."""
    idx = ctx.batch_queue.pop(0)
    ctx.batch_idx = idx
    batch = ctx.batches[idx]
    print(f"  {'─' * 50}")
    print(f"  batch {idx + 1}/{len(ctx.batches)}: {len(batch)} stems")
    # Temporary PASS set = clean + this batch; everything else TODO.
    saved_status = dict(ctx.stem_status)
    for k in ctx.stem_status:
        ctx.stem_status[k] = st.STATE_TODO
    for k in ctx.clean | set(batch):
        if k in ctx.stem_status:
            ctx.stem_status[k] = st.STATE_PASS
    try:
        ctx.build_ok, ctx.output, ctx.fail_details, ctx.bench_elapsed = \
            build.build_and_bench(ctx)
    finally:
        ctx.stem_status = saved_status
    return NEXT


@register
def bisect_batch_classify(ctx) -> str:
    """Batch PASS → clean; FAIL → suspect (single stem → bad apple)."""
    bc = bench.parse_bench_counts(ctx.output)
    batch = ctx.batches[ctx.batch_idx]
    passed = ctx.build_ok and bc['crash'] == 0 and bc['timeout'] == 0 \
        and bc['diff'] == 0
    if passed:
        ctx.clean |= set(batch)
        ctx.suspect = [k for k in ctx.suspect if k not in set(batch)]
        print(f"    {C['green']}batch PASS{C['reset']} — {len(batch)} stems "
              f"→ clean (clean={len(ctx.clean)}, "
              f"suspect={len(ctx.suspect)})")
    else:
        if len(batch) == 1:
            ctx.bad |= set(batch)
            ctx.suspect = [k for k in ctx.suspect if k not in set(batch)]
            print(f"    {C['red']}BAD APPLE{C['reset']}: {batch[0]}")
        else:
            ctx.suspect = batch  # re-split next level
            print(f"    {C['yellow']}batch FAIL{C['reset']} — {len(batch)} "
                  f"stems stay suspect")
    return NEXT


@register
def bisect_checkpoint(ctx) -> str:
    ckpt = ctx.target_dir / CKPT_NAME
    ckpt.write_text(json.dumps(
        {'clean': sorted(ctx.clean), 'suspect': sorted(ctx.suspect),
         'bad': sorted(ctx.bad),
         'updated': time.strftime('%Y-%m-%d %H:%M:%S')}, indent=2))
    return NEXT


@register
def bisect_report(ctx) -> str:
    if ctx.bad:
        print(f"\n{ts()} {C['red']}Bad apples ({len(ctx.bad)}):{C['reset']}")
        for k in sorted(ctx.bad):
            print(f"  {k}")
    else:
        print(f"\n{ts()} {C['green']}No bad apples — all {len(ctx.clean)} "
              f"stems are clean{C['reset']}")
    print(f"{ts()} clean={len(ctx.clean)}, suspect={len(ctx.suspect)}, "
          f"bad={len(ctx.bad)}")
    return NEXT


# ── flow factory ──────────────────────────────────────────────
def bisect_flow(ctx) -> list:
    return [
        'bisect_prepare',
        {'loop': 'bisect_loop',
         'cond': bisect_has_suspect,
         'body': [
             'bisect_split',
             {'loop': 'batch_loop',
              'cond': bisect_has_batch,
              'body': [
                  'bisect_batch_build',
                  'bisect_batch_classify',
                  'bisect_checkpoint',
              ]},
         ]},
        'bisect_report',
    ]
