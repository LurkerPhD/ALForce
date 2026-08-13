"""Bisect flow modules (find_bad_apples): quickly locate which stems'
.cpp files break a large converted set.

Intuition: start with suspect = stems in the --target states (default all
PASS); split into batches; build + benchmark each batch as the PASS set; a
passing batch joins `clean`, failing batches keep splitting until single
stems are isolated (bad apples).  Checkpoint per batch so the run can
resume.

Two traversal modes (default depth-first; --bfs for breadth-first):
  - DFS: a failing batch is split and re-tested immediately (stack).
  - BFS: failing batches accumulate a `pending` level, promoted to fresh
    batches only after the current level is exhausted.

Unlike v1, the temporary PASS set lives in memory (ctx.stem_status) —
f2c_state.json is never touched.
"""


import json
import shutil


from .. import bench
from .. import build
from .. import count
from .. import state as st
from .. import log
from ..log import C
from ..mod import NEXT, ABORT, register

CKPT_NAME = 'bisect_ckpt.json'
LOG_DIR = 'bisect_logs'


def bisect_has_batch(ctx) -> bool:
    return bool(getattr(ctx, 'batch_queue', [])) or \
        bool(getattr(ctx, 'pending', []))


def _split(keys, n_batches):
    """Split *keys* into contiguous batches."""
    size = max(1, (len(keys) + n_batches - 1) // n_batches)
    return [keys[i:i + size] for i in range(0, len(keys), size)]


def _normalize_states(states) -> set[str]:
    """Normalize CLI state names (case/underscore-insensitive) to canonical
    state constants; unknown names are dropped with a warning.

    State VALUES are the canonical spellings (e.g. 'BUILD_FAIL', 'DIFF'),
    which may differ from the constant names (STATE_BUILD → 'BUILD_FAIL'),
    so the alias table is keyed by value.
    """
    aliases = {getattr(st, name): getattr(st, name)
               for name in dir(st) if name.startswith('STATE_')}
    aliases.update({'FAIL': st.STATE_BUILD})  # legacy alias
    out = set()
    for s in (states or [st.STATE_PASS]):
        key = str(s).upper().replace('-', '_')
        if key in aliases:
            out.add(aliases[key])
        else:
            log.warn(f"unknown --target value {s!r} — ignored")
    return out or {st.STATE_PASS}


# ── modules ───────────────────────────────────────────────────
@register
def bisect_prepare(ctx) -> str:
    """Build the full stem set (scan sources), then the initial suspect set
    from f2c_state.json stems whose state is in --target (default PASS) or
    --suspect keys; checkpoint resume when --resume given."""
    import convert_project
    ctx.stem_status = st.load_state(ctx.state_path)
    scan_sources = getattr(convert_project, 'scan_sources_for_config',
                           convert_project.scan_sources)
    all_sources = scan_sources(ctx.cfg)
    stem_to_subdir = convert_project.build_stem_map(
        all_sources, ctx.cfg['source_dirs'])
    for src in all_sources:
        ctx.stem_status.setdefault(f"{stem_to_subdir[src.stem]}/{src.name}",
                                   st.STATE_TODO)
    ctx.bisect_log_dir = ctx.target_dir / LOG_DIR
    if getattr(ctx.args, 'resume', False):
        ckpt = ctx.target_dir / CKPT_NAME
        if ckpt.exists():
            # --target is ignored on resume (suspect comes from the
            # checkpoint).  Reject a non-default target explicitly instead
            # of silently bisecting the wrong state set.
            target = getattr(ctx.args, 'target', None)
            if target and _normalize_states(target) != {st.STATE_PASS}:
                log.error(f"--resume ignores --target; the checkpoint "
                          f"already records the suspect set.  Re-run "
                          f"without --target (or delete {CKPT_NAME} to "
                          f"restart).")
                return ABORT
            data = json.loads(ckpt.read_text())
            ctx.clean = set(data['clean'])
            ctx.suspect = list(data['suspect'])
            ctx.bad = set(data['bad'])
            ctx.bisect_log_seq = data.get('log_seq', 0)
            ctx.pending = list(data.get('pending', []))
            # Resume starts with a FULL purge.  The curr/ build dir may hold
            # .o left over from the interrupted iteration (partial
            # _clean_objects_changed + partial make), whose compilation mode
            # no longer matches any in-memory converted set.  Forcing
            # prev_converted=None makes the first build a full clean;
            # incremental object cleanup resumes from iteration 2 on.
            ctx.cur_converted = None
            ctx.batch_queue = [(b, 1) for b in reversed(_split(
                ctx.suspect, getattr(ctx.args, 'batches', 4)))]
            log.info(f"resumed: clean={len(ctx.clean)}, "
                  f"suspect={len(ctx.suspect)}, bad={len(ctx.bad)}")
            return NEXT
    if getattr(ctx.args, 'all_cpp', False):
        # Legacy v1 ``--all-cpp``: the suspect set is the entire stem
        # population, not just stems whose current state is in --target.
        # The full-C++ probe runs after this module; if it fails, bisect
        # splits every stem, exactly like v1's all-PASS start.
        ctx.suspect = list(ctx.stem_status)
    elif getattr(ctx.args, 'suspect', None):
        ctx.suspect = [k for k in ctx.args.suspect if k in ctx.stem_status]
        missing = [k for k in ctx.args.suspect if k not in ctx.stem_status]
        if missing:
            log.info(f"{C['yellow']}WARN:{C['reset']} unknown suspect "
                  f"keys: {missing}")
    else:
        states = _normalize_states(getattr(ctx.args, 'target', ['PASS']))
        ctx.suspect = [k for k, v in ctx.stem_status.items()
                       if v in states]
    ctx.clean = set()
    ctx.bad = set()
    ctx.bisect_log_seq = 0
    ctx.pending = []
    # reversed so pop() (stack top) yields batches in lexical order:
    # a42a8..conm2s first, not ifs2p..mred2f.
    ctx.batch_queue = [(b, 1) for b in reversed(_split(
        ctx.suspect, getattr(ctx.args, 'batches', 4)))]
    if ctx.bisect_log_dir.exists():
        shutil.rmtree(ctx.bisect_log_dir)
    states = getattr(ctx.args, 'target', None) or ['PASS']
    if getattr(ctx.args, 'all_cpp', False):
        log.info(f"{'BFS' if getattr(ctx.args, 'bfs', False) else 'DFS'} "
              f"all-cpp bisect: {len(ctx.suspect)} stems (all stems as C++), "
              f"{getattr(ctx.args, 'batches', 4)} batches per level")
    else:
        log.info(f"{'BFS' if getattr(ctx.args, 'bfs', False) else 'DFS'} "
              f"bisect: {len(ctx.suspect)} suspect stems "
              f"(target states: {', '.join(map(str, states))}), "
              f"{getattr(ctx.args, 'batches', 4)} batches per level")
    return NEXT


@register
def bisect_all_cpp_probe(ctx) -> str:
    """Run one full-C++ build+benchmark before bisecting (``--all-cpp``).

    v1 ``--all-cpp`` started by testing every stem as C++.  A green full-C++
    build exits immediately (no need to bisect); a failing one lets the
    normal bisect loop split the all-stem suspect set.  The full-C++ status
    is temporary: ``f2c_state.json`` is left untouched, matching the v2
    bisect contract.
    """
    if not getattr(ctx.args, 'all_cpp', False):
        return NEXT
    saved_status = dict(ctx.stem_status)
    for k in ctx.stem_status:
        ctx.stem_status[k] = st.STATE_PASS
    try:
        ctx.build_ok, ctx.output, ctx.fail_details, ctx.bench_elapsed = \
            build.build_and_bench(ctx, clean=False,
                                  prev_converted=None,
                                  incremental_override=False)
    finally:
        ctx.stem_status = saved_status
    ctx.bisect_log_seq += 1
    log_path = ctx.bisect_log_dir / \
        f'{ctx.bisect_log_seq:03d}_all_cpp.log'
    log.write_log(log_path, ctx.output)
    bc = count.BenchCounts.parse(ctx.output)
    passed = ctx.build_ok and bc.crash == 0 and bc.timeout == 0 \
        and bc.diff == 0
    if passed:
        ctx.clean = set(ctx.stem_status)
        ctx.suspect = []
        ctx.bad = set()
        ctx.batch_queue = []
        log.ok(f"All {len(ctx.clean)} stems PASS as C++ — nothing to bisect")
        return NEXT
    log.warn(f"Full C++ has failures "
          f"({bc.diff} diff, {bc.crash} crash, {bc.timeout} timeout) — "
          f"bisecting all {len(ctx.suspect)} stems")
    return NEXT


@register
def bisect_batch_build(ctx) -> str:
    """Build + benchmark one batch as the temporary PASS set (in-memory).

    Builds incrementally: only .o whose compilation mode changed between
    the previous iteration's PASS set and this one are removed; make
    reuses every unchanged object (the clean set grows monotonically, so
    its .o — and all pure-Fortran .o — never need rebuilding).  The first
    iteration has no previous set, so it degenerates to a full build.
    Full build+bench output is written to bisect_logs/{seq:03d}.log for
    later diagnosis.
    """
    batch, level = ctx.batch_queue.pop()
    ctx.batch = batch
    ctx.batch_level = level
    log.raw(f"  {'─' * 50}")
    log.raw(f"  batch ({len(batch)} stems | {level} level): "
          f"{batch[0]} .. {batch[-1]}")
    # Record the previous converted (PASS+WIP) set for incremental .o
    # cleanup, then this iteration's converted set = clean ∪ batch.
    ctx.prev_converted = getattr(ctx, 'cur_converted', None)
    ctx.cur_converted = set(ctx.clean) | set(batch)
    # Temporary PASS set = clean + this batch; everything else TODO.
    saved_status = dict(ctx.stem_status)
    for k in ctx.stem_status:
        ctx.stem_status[k] = st.STATE_TODO
    for k in ctx.clean | set(batch):
        if k in ctx.stem_status:
            ctx.stem_status[k] = st.STATE_PASS
    try:
        ctx.build_ok, ctx.output, ctx.fail_details, ctx.bench_elapsed = \
            build.build_and_bench(ctx, clean=False,
                                  prev_converted=ctx.prev_converted,
                                  incremental_override=False)
    finally:
        ctx.stem_status = saved_status
    ctx.bisect_log_seq += 1
    log_path = ctx.bisect_log_dir / f'{ctx.bisect_log_seq:03d}.log'
    log.write_log(log_path, ctx.output)
    return NEXT


@register
def bisect_batch_classify(ctx) -> str:
    """Batch PASS → clean; FAIL → split deeper (single stem → bad apple)."""
    bc = count.BenchCounts.parse(ctx.output)
    batch = ctx.batch
    passed = ctx.build_ok and bc.crash == 0 and bc.timeout == 0 \
        and bc.diff == 0
    if passed:
        ctx.clean |= set(batch)
        ctx.suspect = [k for k in ctx.suspect if k not in set(batch)]
        log.ok(f"— {len(batch)} stems "
              f"→ clean (clean={len(ctx.clean)}, "
              f"suspect={len(ctx.suspect)})")
    else:
        if len(batch) == 1:
            ctx.bad |= set(batch)
            ctx.suspect = [k for k in ctx.suspect if k not in set(batch)]
            log.fail(f"{batch[0]}")
        elif getattr(ctx.args, 'bfs', False):
            # Breadth-first: accumulate the failing batch, re-split it
            # only after the current level's batches are all tested.
            ctx.pending.extend(batch)
            log.warn(f"— {len(batch)} "
                  f"stems stay suspect (BFS level)")
        else:
            # Depth-first: split this batch and push sub-batches onto the
            # stack so the next build digs into this failure immediately.
            sub_batches = _split(batch, getattr(ctx.args, 'batches', 4))
            ctx.batch_queue.extend(
                (sb, ctx.batch_level + 1) for sb in reversed(sub_batches))
            log.warn(f"— {len(batch)} "
                  f"stems → {len(sub_batches)} sub-batches "
                  f"(depth-first, level {ctx.batch_level + 1})")
    return NEXT


@register
def bisect_refill(ctx) -> str:
    """BFS: promote the pending level into fresh batches for the next level.
    No-op under DFS (pending stays empty)."""
    if getattr(ctx.args, 'bfs', False) and not ctx.batch_queue and ctx.pending:
        ctx.bfs_level = getattr(ctx, 'bfs_level', 1) + 1
        ctx.batch_queue = [(b, ctx.bfs_level) for b in reversed(_split(
            ctx.pending, getattr(ctx.args, 'batches', 4)))]
        ctx.pending = []
        log.info(f"level: {ctx.bfs_level} — {len(ctx.batch_queue)} batches "
              f"(size ≤ {max(len(b) for b, _ in ctx.batch_queue)})")
    return NEXT


@register
def bisect_checkpoint(ctx) -> str:
    ckpt = ctx.target_dir / CKPT_NAME
    ckpt.write_text(json.dumps(
        {'clean': sorted(ctx.clean), 'suspect': sorted(ctx.suspect),
         'bad': sorted(ctx.bad), 'log_seq': ctx.bisect_log_seq,
         'pending': sorted(getattr(ctx, 'pending', [])),
         'cur_converted': sorted(getattr(ctx, 'cur_converted', [])),
         'updated': log.now_str()}, indent=2))
    return NEXT


@register
def bisect_report(ctx) -> str:
    if ctx.bad:
        log.fail(f"Bad apples ({len(ctx.bad)}):", indent=0)
        for k in sorted(ctx.bad):
            log.raw(f"  {k}")
    else:
        log.ok(f"No bad apples — all {len(ctx.clean)} stems are clean",
               indent=0)
    log.info(f"clean={len(ctx.clean)}, suspect={len(ctx.suspect)}, "
             f"bad={len(ctx.bad)}")
    return NEXT


# ── flow factory ──────────────────────────────────────────────
@register
def bisect_ensure_origin(ctx) -> str:
    """Ensure the benchmark baseline (origin) exists before bisecting.

    Every batch build runs the benchmark against --baseline; without it
    benchmark.py exits with 'ERROR: baseline directory not found' and every
    batch is misjudged a failure.  Generate the origin from the original
    build once up front, like the EDD loop does.
    """
    if not bench.ensure_origin(ctx, mode=getattr(ctx.args, 'mode', 'debug'),
                               timeout=1800):
        return ABORT
    return NEXT


@register
def bisect_baseline(ctx) -> str:
    """Build + benchmark the current clean set as ONE version before any
    N-way split (resume only).

    On --resume the clean set is the already-PASS foundation restored from
    the checkpoint; if it does not hold together as a single build, the
    split results are meaningless — every batch inherits the broken base.
    A fresh (non-resume) run has an empty clean set (pure-Fortran start) and
    never reaches this step.  Aborts on a failing baseline.
    """
    saved_status = dict(ctx.stem_status)
    for k in ctx.stem_status:
        ctx.stem_status[k] = st.STATE_TODO
    for k in ctx.clean:
        if k in ctx.stem_status:
            ctx.stem_status[k] = st.STATE_PASS
    try:
        ok, output, fail_details, _elapsed = build.build_and_bench(ctx)
    finally:
        ctx.stem_status = saved_status
    bc = count.BenchCounts.parse(output)
    passed = ok and bc.crash == 0 and bc.timeout == 0 and bc.diff == 0 \
        and not fail_details
    if passed:
        log.ok(f"baseline clean-set build+bench OK "
              f"({len(ctx.clean)} stems)")
        return NEXT
    log.error(f"baseline clean-set FAILED: "
              f"{fail_details or 'build failed'} — aborting bisect")
    return ABORT


def bisect_flow(ctx) -> list:
    return [
        'bisect_ensure_origin',
        'bisect_prepare',
        'bisect_all_cpp_probe',
        {'branch': 'baseline',
         'selector': lambda c: 'resume' if getattr(c.args, 'resume', False)
                               else 'fresh',
         'cases': {'resume': ['bisect_baseline'], 'fresh': []}},
        {'loop': 'bisect_loop',
         'cond': bisect_has_batch,
         'body': [
             'bisect_batch_build',
             'bisect_batch_classify',
             'bisect_checkpoint',
             'bisect_refill',
         ]},
        'bisect_report',
    ]
