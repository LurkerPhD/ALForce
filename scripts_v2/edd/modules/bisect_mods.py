"""Bisect flow modules (find_bad_apples): quickly locate which stems'
.cpp files break a large converted set.

Suspect stems are first partitioned into MODULE/USE dependency layers
(consumers before producers).  Each layer is then bisected depth-first:
split into batches; build + benchmark each batch as the temporary PASS set;
a passing batch joins `clean`, failing batches keep splitting until single
stems are isolated (bad apples).  Producers whose consumers are not all
clean stay deferred in the suspect set.

Checkpoint per batch so the run can resume.

Unlike v1, the temporary PASS set used for a single build stays in memory,
but confirmed clean/bad/fix outcomes are synced back to f2c_state.json as
the bisect progresses.
"""


import json
import re
import shutil
from pathlib import Path


from alcorpora.verify import reference as bench
from .. import build
from alcorpora.verify import counts as count
from .. import decision
from .. import dependency
from .. import reconcile
from .. import state as st
from alcorpora.verify import log
from .. import webprogress
from alcorpora.verify.log import Action
from ..mod import NEXT, ABORT, AGENT_FAILED, register, run_flow

# The web-progress artifacts are shared with edd_loop (see edd/progress.py):
# same page, same file names, same event stream.  The bisect keeps its own
# LOG_DIR — the per-batch logs it writes are its own diagnostic artifact.
LOG_DIR = 'bisect_logs'
CKPT_NAME = webprogress.CKPT_NAME
EVENTS_NAME = webprogress.EVENTS_NAME
GRAPH_NAME = webprogress.GRAPH_NAME


def bisect_has_batch(ctx) -> bool:
    done = set(getattr(ctx, 'clean', ()) or ()) | set(getattr(ctx, 'bad', ()) or ())
    if any(k not in done for b, _, _ in (getattr(ctx, 'batch_queue', None) or ()) for k in b):
        return True
    return any(k not in done for _, ks in (getattr(ctx, 'layer_queue', None) or ()) for k in ks)


def _split(keys, n_batches):
    """Split *keys* into contiguous batches."""
    size = max(1, (len(keys) + n_batches - 1) // n_batches)
    return [keys[i:i + size] for i in range(0, len(keys), size)]


def _batch_stems_verified(ctx, batch) -> bool:
    """True when every batch stem actually compiled as C++ this build.

    A batch build is only meaningful if its stems were compiled from
    their .cpp.  If the overlay apply silently failed (stem still .f90,
    or no .cpp destination), the stem falls back to native Fortran, the
    build may still succeed, and the batch is judged clean without ever
    testing the C++ — a false clean (the all-cpp bisect bug family).

    The judgement belongs to the CORPUS: only its builder knows where the
    overlay lives, how a converted source is spelled there, and where the
    objects land.  This used to hardcode MYSTRAN's layout
    (``build_curr/src_overlay/Source`` + ``build_curr/_build`` +
    ``<stem>.cpp.o``) and treat "those paths are absent" as "not
    applicable -> verified".  That made the guard DEAD for two of the three
    corpora: NASTRAN-95 has no ``src_overlay`` at all, LAPACK overlays to
    ``src_overlay/SRC`` and names objects ``<stem>.f.o``.  Verified by
    handing it a stem that does not exist — it still answered "verified".

    No fallback that silently returns True: a builder without the
    capability is a contract violation and is reported as one.
    """
    builder = getattr(ctx, 'builder', None)
    verify = getattr(builder, '_stem_compiled_as_cpp', None)
    if not callable(verify):
        log.action(
            f"{getattr(builder, '__name__', 'builder')} does not implement "
            f"_stem_compiled_as_cpp — cannot tell whether a clean batch really "
            f"compiled as C++; refusing to record an unverified clean",
            action=Action.ERROR)
        return False
    cand = getattr(ctx, 'cpp_candidates', None)
    return all(verify(ctx.build_curr, stem, cand) for stem in batch)


def _build_line_counts(all_sources, stem_to_subdir) -> dict[str, int]:
    """Map each stem key to its Fortran source line count.

    Thin alias for the shared implementation in ``edd.dependency`` — the same
    ordering is what ``edd_loop`` now schedules by, so it lives with the
    dependency index both flows read rather than in this module.
    """
    return dependency.build_line_counts(all_sources, stem_to_subdir)


def _effective_statuses(ctx) -> dict[str, str]:
    """Build the status map used by dependency gating during bisection.

    Only *clean* stems count as PASS.  Everything else (including the current
    suspect batch and bad apples) is still a Fortran consumer for the purpose
    of blocking a producer.  Fallback-to-Fortran stems land in ``ctx.bad``
    (their C++ conversion failed — they are bad apples the user chose not to
    fix), so they correctly block their producers.
    """
    return {k: (st.STATE_PASS if k in ctx.clean else st.STATE_TODO)
            for k in ctx.stem_status}


def _save_state(ctx) -> None:
    """Persist the current in-memory stem status when a save hook exists."""
    save = getattr(ctx, 'save', None)
    if save is not None:
        save()


# ── web progress artifacts ─────────────────────────────────────
# Thin delegations to edd/progress.py, which edd_loop shares.  The bisect's
# own scope (ctx.suspect / ctx.clean / ctx.bad) is passed in here; the shared
# module knows nothing about bisect state.
def _emit_event(ctx, event: dict) -> None:
    """Append one JSON event to the shared progress stream (append-only)."""
    webprogress.emit_event(ctx, event)


def _publish_web(ctx) -> None:
    """Write every web-progress artifact (graph, fresh events, page, ckpt)."""
    webprogress.publish_web(ctx, suspect=ctx.suspect, clean=ctx.clean,
                         bad=ctx.bad)


def _build_layer_queue(ctx) -> list[tuple[int, list[str]]]:
    """Group the current suspect set into dependency-ordered DFS layers,
    ordering each layer's stems by source line count ascending.

    Thin wrapper over ``dependency.layered_groups`` — the shared ordering that
    ``edd_loop`` now schedules by too.  The suspect/status pre-filter is
    applied HERE (not inside the shared helper) so this flow keeps its exact
    semantics: only stems that are both suspects and known are scheduled.
    """
    queued = {k for b, _, _ in (getattr(ctx, 'batch_queue', None) or ()) for k in b}
    done = set(getattr(ctx, 'clean', ()) or ()) | set(getattr(ctx, 'bad', ()) or ())
    skip = queued | done
    return dependency.layered_groups(
        ctx.deps,
        {k for k in ctx.suspect if k in ctx.stem_status and k not in skip},
        getattr(ctx, 'stem_line_counts', {}))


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
            log.action(f"unknown --target value {s!r} — ignored",
                       action=Action.WARN)
    return out or {st.STATE_PASS}


# ── modules ───────────────────────────────────────────────────
@register
def bisect_prepare(ctx) -> str:
    """Build the full stem set (scan sources), then the initial suspect set
    from f2c_state.json stems whose state is in --target (default PASS);
    checkpoint resume when --resume given."""
    from . import edd_mods
    # The MODULE/USE dependency index is read from the pipeline parse.json,
    # which exists only after conversion.  Convert first (mirroring
    # edd_loop's edd_ensure_candidates → edd_load_state ordering) so a
    # fresh target gets a real index — otherwise every stem lands in one
    # flat layer and consumer-before-producer bisection is lost.
    edd_mods.edd_ensure_candidates(ctx)
    # The conversion's OWN failures — stems that produced no .cpp — are
    # repaired HERE, by the same module edd_loop runs at this exact point in
    # its flow (between ``edd_ensure_candidates`` and the state load), so
    # find_bad_apples has the EDD loop's F2C_FAIL capability rather than a
    # second implementation of it.
    #
    # Without this the stem is bisected like any other: with no .cpp the
    # overlay asks CMake for a file that is not there ("Cannot find source
    # file: <stem>.cpp"), the batch fails at CONFIGURE, the stem walks down
    # to a single-stem BUILD_FAIL and the fix agent is handed the literal
    # string "BUILD_FAIL" instead of the generator's own error for that stem.
    # Under the default ``--target PASS`` it is not even a suspect
    # (``_normalize_states`` filters by state), so nothing acted on it at
    # all.
    #
    # The trigger is the artifact, not a state word: ``edd_fix_f2c_failures``
    # selects from the conversion's own record and its loop guard is
    # ``_translated`` — whether the stem now HAS a ``.cpp``.  It never asks
    # ``decision.classify``, whose range {BUILD_FAIL, DIFF, TIMEOUT, SLOW,
    # CRASHED, PASS} cannot contain F2C_FAIL by construction.  It is a no-op
    # without ``--fix`` and when ``fix_trigger_states`` drops F2C_FAIL, the
    # same two gates the EDD loop and the per-stem fix honour.
    # ``--fix`` is read the way every other bisect module reads it
    # (``getattr(..., 'fix', False)``) so a context that never carries the
    # flag — the flow's own unit fixtures — is not crashed by the call; the
    # module keeps the authoritative gate either way.
    if getattr(ctx, 'fix', False):
        if edd_mods.edd_fix_f2c_failures(ctx) == AGENT_FAILED:
            return AGENT_FAILED
    # Phase ② of the same three-phase division (① F2C_FAIL → ② BUILD_FAIL →
    # ③ runtime): with the conversion settled, build the WHOLE tree as C++
    # once and repair its compile errors before any bisecting starts.  It is
    # the same module edd_loop runs at this point in its flow, and it owns
    # its own gate (``--fix`` AND BUILD_FAIL in edd.fix_trigger_states), so
    # it is called unconditionally — a context without the flag is a no-op.
    #
    # It temporarily marks every stem PASS (that IS the all-C++ build) and
    # RESTORES the pre-sweep table before returning.  The ``load_state``
    # below therefore reads the REAL conversion state: bisect suspects come
    # from a state comparison, so an all-PASS table left on disk would make
    # every stem a suspect and the whole bisection meaningless.
    if edd_mods.edd_fix_build_failures(ctx) == AGENT_FAILED:
        return AGENT_FAILED
    ctx.stem_status = st.load_state(ctx.state_path)
    # edd_ensure_candidates guarantees cpp_candidates *presence* AND
    # *freshness* (the single ensure_current choke point); the dependency
    # index below is read from cpp_candidates/parse.json, so it must be
    # built from the same parse.json the probe will build from (the
    # BD_PARAM_USE_IFs bug — an outdated parse.json misclassifies module
    # producers whose USE edges predate the reconvert).
    reconcile.ensure_current(ctx)
    try:
        all_sources, stem_to_subdir = edd_mods.build_dependency_index(ctx)
    except ValueError as exc:
        log.action(f"module dependency analysis failed: {exc}",
                   action=Action.ERROR)
        return ABORT
    for src in all_sources:
        ctx.stem_status.setdefault(f"{stem_to_subdir[src]}/{src.name}",
                                   st.STATE_TODO)
    # Rebuild after newly-discovered stems were appended; the helper is the
    # same dependency-indexing code used by the EDD loop.
    try:
        edd_mods.build_dependency_index(ctx)
    except ValueError as exc:
        log.action(f"module dependency analysis failed: {exc}",
                   action=Action.ERROR)
        return ABORT
    # Source line counts drive intra-layer ordering (smallest first), so a
    # fresh target and --resume both have them before the layer queue forms.
    ctx.stem_line_counts = _build_line_counts(all_sources, stem_to_subdir)
    ctx.bisect_log_dir = ctx.target_dir / LOG_DIR
    if getattr(ctx.args, 'resume', False):
        ckpt = ctx.target_dir / CKPT_NAME
        if ckpt.exists():
            # --target is ignored on resume (suspect comes from the
            # checkpoint).  Reject a non-default target explicitly instead
            # of silently bisecting the wrong state set.
            target = getattr(ctx.args, 'target', None)
            if target and _normalize_states(target) != {st.STATE_PASS}:
                log.action(f"--resume ignores --target; the checkpoint "
                           f"already records the suspect set.  Re-run "
                           f"without --target (or delete {CKPT_NAME} to "
                           f"restart).", action=Action.ERROR)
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
            ctx.batch_queue = []
            ctx.batch_meta = []
            ctx.timeout_retried = set()
            ctx.layer_queue = _build_layer_queue(ctx)
            ctx.all_cpp_probe_passed = False
            _save_state(ctx)
            _publish_web(ctx)
            log.action(f"resumed: clean={log.color(str(len(ctx.clean)), 'green')}, "
                       f"suspect={len(ctx.suspect)}, bad={len(ctx.bad)}",
                       action=Action.INFO)
            return NEXT
    if getattr(ctx.args, 'all_cpp', False):
        # Legacy v1 ``--all-cpp``: the suspect set is the entire stem
        # population, not just stems whose current state is in --target.
        # The full-C++ probe runs after this module; if it fails, bisect
        # splits every stem, exactly like v1's all-PASS start.
        ctx.suspect = list(ctx.stem_status)
    else:
        states = _normalize_states(getattr(ctx.args, 'target', ['PASS']))
        ctx.suspect = [k for k, v in ctx.stem_status.items()
                       if v in states]
    ctx.clean = set()
    ctx.bad = set()
    ctx.bisect_log_seq = 0
    ctx.pending = []
    ctx.all_cpp_probe_passed = False
    ctx.batch_queue = []
    ctx.batch_meta = []
    ctx.timeout_retried = set()
    ctx.layer_queue = _build_layer_queue(ctx)
    if ctx.bisect_log_dir.exists():
        shutil.rmtree(ctx.bisect_log_dir)
    # A fresh (non-resume) start must not carry the previous run's
    # checkpoint: bisect_ckpt.json records the settled clean/suspect/bad
    # sets and cur_converted — restoring it would resume the old bisection's
    # in-memory state under a new --all-cpp run (a leftover
    # cur_converted=[CHK_OGEL_ZEROS_USE_IFs] misjudged an innocent stem as a
    # bad apple).  --resume keeps it (its restore path above reads
    # bisect_ckpt.json); a fresh start purges it so the next run begins
    # from a clean slate.  The events/graph/html files are regenerated by
    # _publish_web on this same path, so only the checkpoint needs removal.
    (ctx.target_dir / CKPT_NAME).unlink(missing_ok=True)
    states = getattr(ctx.args, 'target', None) or ['PASS']
    if getattr(ctx.args, 'all_cpp', False):
        log.action(f"layered DFS all-cpp bisect: {len(ctx.suspect)} stems "
                   f"(all stems as C++), "
                   f"{getattr(ctx.args, 'batches', 4)} batches per level",
                   action=Action.INFO)
    else:
        log.action(f"layered DFS bisect: {len(ctx.suspect)} suspect stems "
                   f"(target states: {', '.join(map(str, states))}), "
                   f"{getattr(ctx.args, 'batches', 4)} batches per level",
                   action=Action.INFO)
    _save_state(ctx)
    _publish_web(ctx)
    return NEXT


@register
def bisect_all_cpp_probe(ctx) -> str:
    """Run one full-C++ build+benchmark before bisecting (``--all-cpp``).

    v1 ``--all-cpp`` started by testing every stem as C++.  A green full-C++
    build exits immediately (no need to bisect); a failing one lets the
    normal bisect loop split the all-stem suspect set.  If the probe passes,
    the result is authoritative and synced back to ``f2c_state.json`` (all
    stems PASS).  A failing probe restores the in-memory status and leaves
    the state file for the subsequent bisect to update stem by stem.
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
    # The probe applied EVERY stem as C++ in the overlay and does not roll
    # the files back.  Record the full converted set so the first batch's
    # targeted restore (prev_converted - pass_wip) undoes the probe instead
    # of no-op'ing on prev_converted=None — which left all ~1964 .cpp in
    # place and made every batch build compile the full set, failing on
    # unrelated TODO-stem compile errors (observed 2026-08-28: 229→77→26→
    # 9→3→1 all FAIL, innocent PASS stem CHK_OGEL_ZEROS_USE_IFs misjudged
    # bad apple, EDD fix flow crashed).
    ctx.cur_converted = set(saved_status)
    ctx.bisect_log_seq += 1
    log_path = ctx.bisect_log_dir / \
        f'{ctx.bisect_log_seq:03d}_all_cpp.log'
    log.write_log(log_path, ctx.output)
    bc = count.BenchCounts.parse(ctx.output)
    passed = ctx.build_ok and bc.crash == 0 and bc.timeout == 0 \
        and bc.diff == 0 and not ctx.fail_details
    if passed:
        ctx.clean = set(ctx.stem_status)
        ctx.suspect = []
        ctx.bad = set()
        ctx.batch_queue = []
        ctx.batch_meta = []
        ctx.layer_queue = []
        ctx.all_cpp_probe_passed = True
        for key in ctx.stem_status:
            ctx.stem_status[key] = st.STATE_PASS
        _save_state(ctx)
        _emit_event(ctx, {'type': 'probe', 'outcome': 'clean'})
        log.action(f"All {len(ctx.clean)} stems PASS as C++ — nothing to "
                   f"bisect", action=Action.OK)
        return NEXT
    _emit_event(ctx, {'type': 'probe', 'outcome': 'fail',
                      'diff': bc.diff, 'crash': bc.crash,
                      'timeout': bc.timeout})
    log.action(f"Full C++ has failures "
               f"({bc.diff} diff, {bc.crash} crash, {bc.timeout} timeout) — "
               f"bisecting all {len(ctx.suspect)} stems", action=Action.WARN)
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
    batch, level, parent_seq = ctx.batch_queue.pop()
    ctx.batch = batch
    ctx.batch_level = level
    ctx.cur_parent = parent_seq
    # Reserve this batch's log slot UP FRONT so the screen line names the
    # log file that will receive the build+bench output (timing/attribution
    # while the batch runs, not only after it lands).
    ctx.bisect_log_seq += 1
    ctx.cur_seq = ctx.bisect_log_seq
    _batch_log = ctx.bisect_log_dir / f'{ctx.bisect_log_seq:03d}.log'
    log.raw(f"  {'─' * 50}")
    log.action(f"batch ({len(batch)} stems | {level} level): "
          f"{batch[0]} .. {batch[-1]} — log {_batch_log.name}",
          action=Action.BATCH)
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
                                  incremental_override=False,
                                  keep_going=False)
    finally:
        ctx.stem_status = saved_status
    log.write_log(_batch_log, ctx.output)
    ctx.log_path = _batch_log
    return NEXT


def _fix_bad_stem(ctx, key: str) -> str:
    """Run the EDD fix flow for one confirmed bad apple.

    Mirrors ``full_cpp_sweep._run_baseline_fix`` / ``stem_apply_fail``:
    the stem gets the same ``ctx.key``/``ctx.stem``/``ctx.baseline`` context
    that ``edd_loop --fix`` builds before invoking ``fix_flow``.  That flow
    owns error-to-test extraction, tdd repair, and reconvert-if-src-changed
    (``edd_reconvert``), so re-running f2c follows EDD exactly.
    """
    from ..modules.error_to_test_mods import fix_flow

    ctx.baseline = False
    ctx.key = key
    ctx.stem = Path(key.split('/', 1)[1]).stem
    ctx.fix_outcome = 'retry'
    ctx.fail_status = decision.classify(
        ctx.build_ok, ctx.fail_details, count.BenchCounts.parse(ctx.output)
    )
    ctx.fail_details = ctx.fail_details or ctx.fail_status
    sig = run_flow(ctx, fix_flow(ctx))
    if sig == AGENT_FAILED:
        # Agent call failed: stop the whole bisect.  Do not rebuild the
        # dependency index, do not re-dispatch the stem, do not mark giveup.
        log.action(f"agent call failed — stopping the bisect at {key}",
                   action=Action.FAIL)
        ctx.fix_outcome = AGENT_FAILED
        return ctx.fix_outcome
    if sig == ABORT:
        ctx.fix_outcome = 'giveup'
    # The fix flow may have modified src/ and re-run f2c (``edd_reconvert``),
    # invalidating both the dependency graph and the consumer-before-producer
    # order.  Rebuild them from the fresh parse.json, reusing the EDD indexer.
    try:
        from . import edd_mods
        edd_mods.build_dependency_index(ctx)
    except ValueError as exc:
        log.action(f"module dependency analysis failed after fix: {exc}",
                   action=Action.ERROR)
        ctx.fix_outcome = 'giveup'
    return ctx.fix_outcome


def _global_build_failure(ctx, batch) -> str | None:
    """The build error when it is a global one, else None.

    A batch build that fails *before it reaches the batch's own code* says
    nothing about those stems: splitting smaller cannot clear it, so the
    bisect would walk to single stems and mark innocent ones bad.  LAPACK
    2026-09-14: every batch died at CMake configure with

        CMake Error at .../INSTALL/CMakeLists.txt:14 (add_executable):
          Cannot find source file: second_INT_ETIME.f

    and eight levels of splitting took 31 seconds total (a real configure +
    build takes minutes) before recording 45 single-stem fallbacks.

    The test is *attribution*, not a pattern list of CMake phrasings: the
    failure names files, and it is global when none of the names is a stem
    of this batch.  `Cannot find source file: X` where X *is* in the batch
    is ordinary and must keep bisecting — that is the case a retired stem
    creates, and finding it is the point of the bisect.  A compile error
    always names the translation unit it failed on (``a.cpp:12:5``), which
    is the batch's, so it is never mistaken for global.
    """
    output = ctx.output or ''
    if not output:
        return None
    # Names the build mentioned as files.  Both the extension-ful CMake
    # spelling (second_INT_ETIME.f) and the object spelling (alareq.cpp.o)
    # reduce to a stem.
    mentioned = {m.lower() for m in re.findall(
        r'([A-Za-z0-9_.+-]+)\.(?:cpp|f90|f95|f03|f08|'
        r'f77|for|F90|F77|FOR|f|F)\b', output, re.IGNORECASE)}
    if not mentioned:
        return None
    batch_stems = {Path(k).stem.lower() for k in batch}
    if mentioned & batch_stems:
        return None                     # the error IS about this batch
    # The error names files but none of them is in this batch: the build
    # failed on something the batch does not contain.
    first = next((ln.strip() for ln in output.splitlines()
                  if ln.strip().startswith(('CMake Error', 'FAILED:',
                                            'error:', 'Error'))), '')
    return first or 'build failed before reaching the batch'


def _fallback_to_fortran(ctx, key: str) -> None:
    """Retire a stem's C++ artifacts so the build compiles it as Fortran.

    A confirmed bad apple that is not in the fix target stays a bad apple
    (``ctx.bad`` / F2C_FAIL), but with no .cpp/.h anywhere the build contract
    (PASS+WIP use .cpp, everything else .f) compiles the original Fortran
    source and the mixed tree stays green.  Keeping it bad (not clean) is what
    makes dependency gating treat it as a still-Fortran consumer, so its
    producers stay deferred.  Artifacts are regenerated only by the next
    reconvert (src/ change), never hand-restored.

    **By the key's own path, never by basename.**  A ``rglob(f'{stem}.cpp')``
    from a directory root deletes every file of that name anywhere below it,
    which for a corpus with duplicate basenames means retiring ONE bad apple
    destroys its namesakes as well: LAPACK has 18 ``chkxer_64`` (one per
    ``x*_64_sources`` group) and two ``chkxer``, so retiring one retired all
    of them.  Their own targets then had no artifact at all and the link
    failed on ``undefined reference to `chkxer_64_'`` — an error naming no
    file, which the bisect could only read as a global build failure, and the
    run aborted after 33 bad apples.
    """
    rel = Path(key)                       # e.g. TESTING/LIN/chkxer.f
    sub = Path(key).parent
    base = rel.stem                       # for the overlay's own layout
    roots = [getattr(ctx, 'cpp_candidates', None),
             ctx.build_curr / 'src_overlay' / 'Source']
    n_removed = 0
    for root in roots:
        if root is None:
            continue
        # 1) The exact path the key names, relative to this root.  A key that
        #    does not mirror the root's layout simply does not exist here.
        for exact in (root / sub / f'{base}.cpp', root / sub / f'{base}.h'):
            if exact.is_file():
                exact.unlink()
                n_removed += 1
        # 2) The overlay groups sources by their own tree's layout, which is
        #    not always the key's: a generated mirror lives under
        #    ``<target>_64_sources/``.  Match the whole relative path, so a
        #    namesake in another directory is never touched.
        for cand in root.rglob(f'{base}.cpp'):
            if cand.relative_to(root).with_suffix('.f').as_posix() == key:
                for p in (cand, cand.with_suffix('.h')):
                    if p.is_file():
                        p.unlink()
                        n_removed += 1
        # 3) A corpus whose cpp_candidates is FLAT (no per-source dirs — the
        #    e2e fixtures, and any corpus that writes beside the output root)
        #    keeps its file at ``<root>/<stem>.cpp`` while the key still
        #    carries a directory.  Try the key's own name at the root too.
        #    Only when the key HAS a directory: a root-level key is step 1.
        if sub.as_posix() not in ('', '.'):
            for flat in (root / f'{base}.cpp', root / f'{base}.h'):
                if flat.is_file():
                    flat.unlink()
                    n_removed += 1
    build_out = ctx.build_curr / '_build'
    if build_out.is_dir():
        # The object sits at ``<build>/<key's dir>/CMakeFiles/<target>.dir/
        # <srcs>/<stem>.cpp.o``, so its path repeats the key's directory.
        # Match on that directory rather than the basename: an object for a
        # namesake in another directory must survive.
        want = str(sub) if str(sub) != '.' else ''
        for o in list(build_out.rglob(f'{base}.cpp.o')):
            rel = o.relative_to(build_out).as_posix()
            if want and not rel.startswith(want + '/'):
                continue
            o.unlink(missing_ok=True)
            n_removed += 1
    log.action(f"retired {n_removed} artifacts for {key} (fallback to Fortran)",
               action=Action.PURGE)


@register
def bisect_batch_classify(ctx) -> str:
    """Batch PASS → clean; FAIL → split deeper (single stem → bad apple)."""
    bc = count.BenchCounts.parse(ctx.output)
    batch = ctx.batch
    passed = ctx.build_ok and bc.crash == 0 and bc.timeout == 0 \
        and bc.diff == 0 and not ctx.fail_details

    def _batch_event(outcome, **extra):
        event = {
            'type': 'batch',
            'seq': getattr(ctx, 'cur_seq', None),
            'layer': getattr(ctx, 'cur_layer', None),
            'level': ctx.batch_level,
            'parent': getattr(ctx, 'cur_parent', None),
            'stems': sorted(batch),
            'outcome': outcome,
        }
        event.update(extra)
        return event

    # A pure-TIMEOUT failure is frequently environment timing variance: a
    # deck whose runtime sits at the per-deck timeout flips PASS/FAIL with
    # machine load (observed: mitc8 Raasch hook 16-32s on quiet runs vs
    # 60.0s > 60s timeout under load — the batch stems were unrelated).
    # Splitting such a batch — or judging a single stem bad — off one flaky
    # timeout burns an expensive error-to-test/fix flow on an innocent
    # stem.  Retry the same batch once before splitting / declaring a bad
    # apple; the rebuild is incremental so the retry mostly re-runs the
    # benchmark.
    timeout_only = (
        ctx.build_ok and bc.crash == 0 and bc.diff == 0
        and bc.timeout > 0 and ctx.fail_details
        and all(line.startswith(('TIMEOUT', 'SLOW'))
                for line in ctx.fail_details.split('; '))
    )
    retry_key = (tuple(sorted(batch)), ctx.batch_level)
    if timeout_only and retry_key not in ctx.timeout_retried:
        ctx.timeout_retried.add(retry_key)
        ctx.batch_queue.append(
            (batch, ctx.batch_level, getattr(ctx, 'cur_parent', None)))
        _emit_event(ctx, _batch_event('timeout_retry'))
        log.action(
            f"— {len(batch)} stems failed by TIMEOUT only — retrying once "
            f"to rule out timing variance", action=Action.WARN)
        return NEXT

    # A build that failed before reaching the batch's own code cannot be
    # narrowed by splitting: every sub-batch will fail the same way, and the
    # recursion ends by marking innocent single stems bad.  LAPACK
    # 2026-09-14 walked 8 levels in 31 seconds on one CMake configure error
    # and recorded 45 single-stem fallbacks.  Stop and report the real cause
    # instead — the EDD fix flow must be aimed at the build, not at a stem.
    if not ctx.build_ok:
        global_error = _global_build_failure(ctx, batch)
        if global_error:
            ctx.bisect_global_failures = getattr(
                ctx, 'bisect_global_failures', []) + [global_error]
            _emit_event(ctx, _batch_event(
                'global_failure', detail=global_error[:400]))
            log.action(
                f"build failed for a reason that names none of this batch's "
                f"{len(batch)} stem(s) — not bisectable: {global_error[:200]}",
                action=Action.ERROR)
            log.action(
                "a global build/config error is not a bad apple; fix the "
                "build (or the tree it reads) and re-run — refusing to blame "
                "individual stems", action=Action.ERROR)
            return ABORT

    if passed:
        # Guard against false clean: a green build whose batch stems never
        # compiled as C++ (overlay apply failure → silent Fortran fallback)
        # must not promote the batch to clean.  Abort instead of recording
        # an unverified result — the bisect output would be meaningless.
        if not _batch_stems_verified(ctx, batch):
            missing = [k for k in batch
                       if not _batch_stems_verified(ctx, [k])]
            log.action(
                f"batch judged clean but {len(missing)} stem(s) have no "
                f".cpp build artifact (overlay/apply failure): "
                f"{', '.join(missing[:5])} — aborting to avoid a false "
                f"clean", action=Action.ERROR)
            return ABORT
        ctx.clean |= set(batch)
        ctx.suspect = [k for k in ctx.suspect if k not in set(batch)]
        for key in batch:
            ctx.stem_status[key] = st.STATE_PASS
        _save_state(ctx)
        _emit_event(ctx, _batch_event('clean'))
        log.action(log.color(f"— {len(batch)} stems → clean "
              f"(clean={len(ctx.clean)}, "
              f"suspect={len(ctx.suspect)})", 'green'),
              action=Action.OK)
    else:
        if len(batch) == 1:
            key = batch[0]
            # Gate the fix flow on config.json edd.fix_trigger_states, exactly
            # like edd_loop's stem_apply_fail: a state absent from that list
            # (e.g. TIMEOUT removed by the user) never burns an expensive
            # error-to-test/fix flow on the stem.
            status = decision.classify(
                ctx.build_ok, ctx.fail_details, bc)
            fix_triggered = False
            if getattr(ctx.args, 'fix', False) \
                    and status in ctx.tuning.fix_trigger_states:
                fix_triggered = True
                log.action(f"{key} confirmed bad — running EDD fix flow ...",
                           action=Action.AGENT)
                outcome = _fix_bad_stem(ctx, key)
                _emit_event(ctx, {'type': 'fix', 'stem': key,
                                  'outcome': outcome})
                if outcome == AGENT_FAILED:
                    # Agent call failed: stop the whole bisect.  Never
                    # re-queue, re-dispatch, or fall back to Fortran.
                    log.action(f"agent call failed — stopping the "
                               f"bisect at {key}", action=Action.FAIL)
                    return AGENT_FAILED
                if outcome == 'done':
                    # The fix flow left the stem as WIP and may have
                    # reconverted after modifying src/.  Put it back into
                    # the suspect population AND at the front of the build
                    # queue so this bisect re-tests it immediately with the
                    # repaired source.  Re-queueing via the layer queue
                    # alone would bury it behind every earlier dependency
                    # layer (observed: a fixed layer-4 stem was not re-tested
                    # for 1.5h while deeper batches consumed the queue).
                    if key not in ctx.suspect:
                        ctx.suspect.append(key)
                    ctx.batch_queue.append(
                        ([key], ctx.batch_level, None))
                    ctx.layer_queue = _build_layer_queue(ctx)
                    log.action(f"{key} fix done — re-verifying immediately",
                               action=Action.VERIFY)
                    return NEXT
                if outcome == 'retry':
                    log.action(f"{key} fix needs retry — keeping suspect",
                               action=Action.WARN)
                    if key not in ctx.suspect:
                        ctx.suspect.append(key)
                    ctx.layer_queue = _build_layer_queue(ctx)
                    return NEXT
                log.action(f"{key} fix gave up", action=Action.FAIL)
            if not fix_triggered:
                # Not in the fix target (no --fix, or the failure state was
                # removed from edd.fix_trigger_states): fall back to Fortran.
                # The stem's C++ conversion failed — it is a bad apple the
                # user chose not to fix.  Land it in ``ctx.bad`` (NOT clean):
                # (a) dependency gating sees it as a Fortran consumer and
                # correctly blocks its producers — a producer whose consumer
                # fell back must stay deferred; (b) the report lists it as the
                # bad apple it is.  ``_fallback_to_fortran`` retires the
                # .cpp/.h so the build compiles the Fortran source and the
                # mixed tree stays green.
                _fallback_to_fortran(ctx, key)
                ctx.bad |= {key}
                ctx.suspect = [k for k in ctx.suspect if k != key]
                ctx.stem_status[key] = st.STATE_F2C_FAIL
                _save_state(ctx)
                _emit_event(ctx, _batch_event(
                    'fallback', detail='not in fix target — fallback to Fortran'))
                log.action(f"{key} not in fix target — fallback to Fortran "
                           f"(bad={len(ctx.bad)}, suspect={len(ctx.suspect)})",
                           action=Action.WARN)
                return NEXT
            ctx.bad |= set(batch)
            ctx.suspect = [k for k in ctx.suspect if k not in set(batch)]
            for bad_key in batch:
                ctx.stem_status[bad_key] = st.STATE_F2C_FAIL
            _save_state(ctx)
            _emit_event(ctx, _batch_event(
                'bad',
                detail=ctx.fail_details or 'build/benchmark failed',
                log=f"{LOG_DIR}/{getattr(ctx, 'cur_seq', 0):03d}.log"))
            log.action(f"{batch[0]}", action=Action.FAIL)
        else:
            # Depth-first: split this batch and push sub-batches onto the
            # stack so the next build digs into this failure immediately.
            sub_batches = _split(batch, getattr(ctx.args, 'batches', 4))
            ctx.batch_queue.extend(
                (sb, ctx.batch_level + 1, getattr(ctx, 'cur_seq', None))
                for sb in reversed(sub_batches))
            _emit_event(ctx, _batch_event('split', sub=len(sub_batches)))
            log.action(f"— {len(batch)} stems → {len(sub_batches)} "
                       f"sub-batches (depth-first, level "
                       f"{ctx.batch_level + 1})", action=Action.WARN)
    return NEXT


@register
def bisect_layer_start(ctx) -> str:
    """Promote the next dependency layer into DFS batches."""
    if ctx.batch_queue:
        return NEXT

    done = set(getattr(ctx, 'clean', ()) or ()) | set(getattr(ctx, 'bad', ()) or ())
    while ctx.layer_queue and not ctx.batch_queue:
        layer_idx, keys = ctx.layer_queue.pop(0)
        keys = [k for k in keys if k not in done]
        if not keys:
            continue
        ctx.cur_layer = layer_idx
        statuses = _effective_statuses(ctx)
        ready = [k for k in keys if ctx.deps.producer_ready(k, statuses)]
        deferred = [k for k in keys if k not in ready]
        if deferred:
            log.action(f"layer {layer_idx}: {len(deferred)} producer stem(s) "
                       f"deferred (consumers not all clean)",
                       action=Action.WARN)
            for key in deferred:
                ctx.stem_status[key] = st.STATE_TODO
            _save_state(ctx)
        if not ready:
            _emit_event(ctx, {'type': 'layer', 'layer': layer_idx,
                              'ready': [], 'deferred': sorted(deferred)})
            continue

        batches = _split(ready, getattr(ctx.args, 'batches', 4))
        layer_total = len(ready)
        base_depth = 1 if len(batches) > 1 else 0
        pos = 1
        meta_forward: list[dict] = []
        for b in batches:
            lo = pos
            hi = pos + len(b) - 1
            pos = hi + 1
            meta_forward.append({
                'parent_unit_key': '',
                'retest_anchor_uk': '',
                'layer': layer_idx,
                'layer_total': layer_total,
                'slice_start': lo,
                'slice_end': hi,
                'split_depth': base_depth,
                'is_retest': False,
            })
        # reversed so pop() yields batches in the layer's dependency order.
        ctx.batch_queue = [
            (b, layer_idx + 1, None) for b in reversed(batches)
        ]
        ctx.batch_meta = list(reversed(meta_forward))
        _emit_event(ctx, {'type': 'layer', 'layer': layer_idx,
                          'ready': sorted(ready),
                          'deferred': sorted(deferred)})
        log.action(f"layer {layer_idx}: {len(ready)} ready stems → "
                   f"{len(batches)} batch(es)", action=Action.INFO)
    return NEXT


@register
def bisect_checkpoint(ctx) -> str:
    ckpt = ctx.target_dir / CKPT_NAME
    ckpt.write_text(json.dumps(
        {'clean': sorted(ctx.clean), 'suspect': sorted(ctx.suspect),
         'bad': sorted(ctx.bad), 'log_seq': ctx.bisect_log_seq,
         'pending': sorted(getattr(ctx, 'pending') or []),
         # cur_converted is None by design on resume (full-clean start) and
         # before the first batch — never let that reach sorted().
         'cur_converted': sorted(getattr(ctx, 'cur_converted', None) or []),
         'updated': log.now_str()}, indent=2))
    return NEXT


@register
def bisect_report(ctx) -> str:
    if ctx.bad:
        log.action(f"Bad apples ({len(ctx.bad)}):", indent=0,
                   action=Action.FAIL)
        for k in sorted(ctx.bad):
            log.raw(f"  {k}")
    else:
        log.action(f"No bad apples — all {len(ctx.clean)} stems are clean",
                   indent=0, action=Action.OK)
    log.action(f"clean={log.color(str(len(ctx.clean)), 'green')}, "
             f"suspect={len(ctx.suspect)}, bad={len(ctx.bad)}",
             action=Action.SUMMARY)
    _emit_event(ctx, {'type': 'report',
                      'clean': len(ctx.clean),
                      'suspect': len(ctx.suspect),
                      'bad': sorted(ctx.bad)})
    return NEXT


@register
def bisect_final_probe(ctx) -> str:
    """Run one authoritative full-C++ probe after ``--all-cpp`` bisection.

    Bisecting a full-C++ failure isolates individual bad apples, but it does
    not prove that the repaired set as a whole builds and benchmarks.  This
    final probe closes that gap: it temporarily promotes every stem to PASS
    and runs the full build + benchmark once more.  A green result marks the
    state all-PASS; a red result aborts instead of reporting a false success.

    A stem already retired to Fortran by a fallback keeps its own state
    rather than being promoted: its ``.cpp`` was deliberately removed, so
    PASS would ask the build for a file that is not there and the probe would
    die at CMake configure ("Cannot find source file: <stem>.cpp") instead of
    answering the question it exists to answer.
    """
    if not getattr(ctx.args, 'all_cpp', False) or \
            getattr(ctx, 'all_cpp_probe_passed', False):
        return NEXT

    saved_status = dict(ctx.stem_status)
    retired = {k for k, v in saved_status.items()
               if v == st.STATE_F2C_FAIL}
    for k in ctx.stem_status:
        ctx.stem_status[k] = st.STATE_PASS
    for k in retired:
        ctx.stem_status[k] = saved_status[k]
    try:
        build_ok, output, fail_details, _elapsed = build.build_and_bench(
            ctx, clean=False, prev_converted=None, incremental_override=False)
    finally:
        ctx.stem_status = saved_status

    ctx.bisect_log_seq += 1
    log_path = ctx.bisect_log_dir / \
        f'{ctx.bisect_log_seq:03d}_final_all_cpp.log'
    log.write_log(log_path, output)
    bc = count.BenchCounts.parse(output)
    passed = build_ok and bc.crash == 0 and bc.timeout == 0 and bc.diff == 0 \
        and not fail_details
    if not passed:
        _emit_event(ctx, {'type': 'final_probe', 'outcome': 'fail',
                          'diff': bc.diff, 'crash': bc.crash,
                          'timeout': bc.timeout})
        log.action(f"final all-C++ probe FAILED "
                   f"({bc.diff} diff, {bc.crash} crash, {bc.timeout} timeout) "
                   f"— log: {log_path}", action=Action.ERROR)
        return ABORT

    for key in ctx.stem_status:
        ctx.stem_status[key] = st.STATE_PASS
    _save_state(ctx)
    _emit_event(ctx, {'type': 'final_probe', 'outcome': 'pass'})
    log.action(f"final all-C++ probe PASS — {len(ctx.stem_status)} stems PASS",
               action=Action.VERIFY)
    return NEXT


# ── flow factory ──────────────────────────────────────────────
@register
def bisect_ensure_origin(ctx) -> str:
    """Ensure the benchmark baseline (origin) exists before bisecting.

    Every batch build runs the benchmark against --baseline; without it
    the benchmark runner finds no golden and every batch is misjudged a
    failure.  Generate the origin from the original build once up front,
    like the EDD loop does.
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
    # The benchmark wall time is a useful perf signal on its own
    # (mixed-build regression tracking), and the full output is archived to
    # bisect_logs like every batch so a slow/odd baseline is diagnosable
    # after the fact.
    try:
        ok, output, fail_details, bench_elapsed = build.build_and_bench(
            ctx, keep_going=False)
    finally:
        ctx.stem_status = saved_status
    ctx.bisect_log_seq += 1
    ctx.cur_seq = ctx.bisect_log_seq
    log_path = ctx.bisect_log_dir / f'{ctx.bisect_log_seq:03d}.log'
    log.write_log(log_path, output)
    ctx.log_path = log_path
    bc = count.BenchCounts.parse(output)
    passed = ok and bc.crash == 0 and bc.timeout == 0 and bc.diff == 0 \
        and not fail_details
    if passed:
        # Same shape as a batch line: the log path on the summary, the
        # build/bench timing on the two lines build_and_bench logs itself.
        log.action(f"baseline clean-set build+bench OK "
              f"({len(ctx.clean)} stems) — log {log_path.name}",
              action=Action.OK)
        return NEXT
    log.action(f"baseline clean-set FAILED: "
               f"{fail_details or 'build failed'} — aborting bisect "
               f"(log {log_path.name})",
               action=Action.ERROR)
    return ABORT


def bisect_flow(ctx) -> list:
    return [
        'edd_git_critical',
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
             'bisect_layer_start',
             'bisect_batch_build',
             'bisect_batch_classify',
             'bisect_checkpoint',
         ]},
        'bisect_checkpoint',
        'bisect_report',
        'bisect_final_probe',
    ]
