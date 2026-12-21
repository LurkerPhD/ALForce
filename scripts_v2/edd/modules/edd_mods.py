"""EDD flow modules: setup, baseline iteration, single-stem iteration.

The main EDD loop is a composition of these module names (EDD_FLOW
factory).  ctx is an EddContext; modules only touch the fields they own.
"""


import shutil
from pathlib import Path

import convert_project  # noqa: F401  (sys.path set by edd/__init__)

from alcorpora.verify import reference as bench, counts as count
from .. import config
from .. import dependency
from .. import build
from .. import decision
from .. import f2c as f2c_mod
from alcorpora.verify import log
from .. import webprogress
from .. import reconcile
from .. import state as st
from ..config import PROJECT_ROOT, run_setup_if_needed
from ..gitguard import (
    check_critical_clean, corpus_guard_paths, git_status_all)
from alcorpora.verify.log import Action
from alcorpora.verify.log import C
from ..mod import NEXT, EXIT, ABORT, AGENT_FAILED, PAUSED, register
from ..stem import _copy_curr_to_latest, _print_result  # shared helpers


def build_dependency_index(ctx):
    """Scan sources and (re)build ``ctx.deps`` / ``ctx.dep_order``.

    This is the single MODULE/USE indexing entry point shared by the EDD
    loop and ``find_bad_apples``.  The dependency authority is the pipeline
    ``parse.json``; the function returns ``(all_sources, stem_to_subdir)`` so
    callers that need the scan result can reuse it instead of rescanning.
    """
    # Read the plan resolved at config load.  No fallback that re-scans: a
    # consumer able to rebuild this from the raw config is one that will
    # eventually disagree with the front end about it.
    from scripts_v2.build_plan import from_plan
    all_sources, stem_to_subdir = from_plan(ctx.cfg)

    cpp_candidates = getattr(ctx, 'cpp_candidates', None)
    if cpp_candidates is None:
        ctx.deps = dependency.ModuleDependencies(
            order=list(ctx.stem_status))
    else:
        ctx.deps = dependency.build_index(
            cpp_candidates, ctx.stem_status, all_sources, stem_to_subdir,
            ctx.cfg.get('tree_roots'))
    ctx.dep_order = ctx.deps.order

    if ctx.dep_order:
        ordered = {
            key: ctx.stem_status[key] for key in ctx.dep_order
            if key in ctx.stem_status
        }
        for key, value in ctx.stem_status.items():
            if key not in ordered:
                ordered[key] = value
        ctx.stem_status = ordered
    return all_sources, stem_to_subdir


def is_baseline(ctx) -> str:
    return 'baseline' if ctx.is_baseline() else 'stem'


def stem_result_sig(ctx) -> str:
    return 'pass' if ctx.stem_result == st.STATE_PASS else 'fail'


def _prune_units_the_corpus_does_not_own(ctx) -> None:
    """Drop from the state table any stem the corpus's own sources do not.

    The state table is the authority for WHICH units get converted, so a
    third-party unit left in it is converted no matter what the plan says —
    the plan narrowing the conversion set would be silently undone for every
    unit a previous run had already recorded.  Measured: MYSTRAN's table held
    all 3106 units of its build, 1142 of them vendored LAPACK/BLAS/SuperLU/
    METIS/GKlib and generated 64-bit sources that must be built natively, and
    LAPACK's held 3489 generated ``*_64.f`` units the same way.

    Pruning is exact in both directions and that is not an accident: every
    stem the plan names is already a key in the table (the load path appends
    them with ``setdefault``), so the difference is precisely the units that
    stopped being the corpus's own.  The table is written back only when it
    changed, so a healthy corpus pays one comparison and no write.
    """
    from scripts_v2.build_plan import from_plan
    sources, stem_to_subdir = from_plan(ctx.cfg)
    owned = {f'{stem_to_subdir[s]}/{Path(s).name}' for s in sources}
    extra = [k for k in ctx.stem_status if k not in owned]
    if not extra:
        return
    for k in extra:
        del ctx.stem_status[k]
    log.action(f"pruned {len(extra)} unit(s) the corpus does not own from "
               f"the state table ({len(ctx.stem_status)} remain)", action=Action.INFO)
    st.save_state(ctx.state_path, ctx.stem_status)


# ── setup modules ─────────────────────────────────────────────
@register
def edd_git_critical(ctx) -> str:
    """Refuse a dirty critical path only when this run may CHANGE it.

    ``--fix`` (``ctx.fix``) is the run that converts gaps into committed
    tests and edits ``src/``.  Such a run must start from a clean tree, or
    its commit scoping is ambiguous — the reason this guard exists.

    Without ``--fix`` the run only READS: it converts, builds and compares,
    and commits nothing.  A dirty ``tests/`` or ``src/`` then threatens
    nothing, and refusing to start made a verification run impossible
    without committing work-in-progress first.  It is announced as a
    warning instead, so the state the numbers came from is still visible.
    """
    _cfg = getattr(ctx, 'cfg', None) if ctx is not None else None
    _csrc, _cbuild = corpus_guard_paths(_cfg, PROJECT_ROOT)
    critical_dirty = check_critical_clean(PROJECT_ROOT, source_prefix=_csrc,
                                          build_prefix=_cbuild)
    if critical_dirty:
        will_write = ctx is not None and getattr(ctx, 'fix', False)
        if will_write:
            log.action("Uncommitted changes in "
                       "critical paths:", action=Action.ERROR)
            for f in critical_dirty[:20]:
                log.raw(f"      {f}")
            if len(critical_dirty) > 20:
                log.raw(f"      ... and {len(critical_dirty) - 20} more")
            return ABORT
        log.action(f"Uncommitted changes in critical paths "
                   f"({len(critical_dirty)} file(s)) — continuing: this run "
                   f"does not write them (no --fix)", action=Action.WARN)
        return NEXT
    gs = git_status_all(PROJECT_ROOT, source_prefix=_csrc,
                        build_prefix=_cbuild)
    non_critical = [f for f in gs['all'] if f not in critical_dirty]
    if non_critical:
        log.action(f"Non-critical paths have "
                   f"uncommitted changes ({len(non_critical)} file(s)) — "
                   f"continuing", action=Action.WARN)
    return NEXT


@register
def edd_prepare(ctx) -> str:
    ctx.clean_log_dir()
    return NEXT


@register
def edd_setup_sources(ctx) -> str:
    """Run the project ``setup_script`` when its source dirs are absent.

    This restores v1's auto-setup behavior in the module flow: NASTRAN-95 and
    MYSTRAN both declare ``setup_script`` in their JSON config.  It must run
    before candidate conversion/state loading, so a fresh clone can start
    with the benchmark sources downloaded.
    """
    run_setup_if_needed(ctx.cfg)
    return NEXT


@register
def edd_resolve_plan(ctx) -> str:
    """Resolve the corpus plan — now that the reference build has run.

    The plan is normally resolved at config load.  For a corpus whose per-file
    flags come from a compile database (LAPACK), that database is a BUILD
    ARTIFACT: it exists only after the reference build, which is why
    ``edd_loop.py`` loads its config with ``resolve_plan_now=False`` and the
    resolution happens here instead — after ``edd_ensure_origin`` produced the
    database and before ``edd_ensure_candidates`` reads the plan.

    A missing protocol at this point is a real, nameable failure (no protocol
    has been captured for this corpus), so it is an ABORT with a cause rather
    than the exception a startup resolve would have raised.
    """
    try:
        config.ensure_plan(ctx)
    except (ValueError, FileNotFoundError) as exc:
        log.action(f"corpus plan unresolved after the reference build: {exc}",
                   action=Action.ERROR)
        log.action("a corpus is described by its private protocol; capture "
                   "one with ALCorpora/skills/onboard-project and commit it "
                   "beside the corpus", action=Action.ERROR)
        return ABORT
    log.action(f"plan resolved: {len(ctx.cfg['sources'])} source file(s)",
               action=Action.INFO)
    return NEXT


@register
def edd_ensure_candidates(ctx) -> str:
    reconcile.ensure_current(ctx, reset=(not ctx.args.resume))
    return NEXT


def _translated(ctx, key: str) -> bool:
    """Whether *key* now has a conversion product.

    Delegates to the conversion phase's own judgment (``f2c.translated``) so
    the loop and the post-conversion marking can never disagree about what
    "converted" means.
    """
    return f2c_mod.translated(ctx.cpp_candidates, key)


@register
def edd_fix_f2c_failures(ctx) -> str:
    """Cycle the stems the whole-corpus conversion could not translate
    through the SAME fix sub-process the per-stem path uses.

    ``edd_ensure_candidates`` marks every unit that produced no ``.cpp`` as
    F2C_FAIL, and nothing downstream consumed that state: the per-stem fix
    (``stem_apply_fail``) is gated on ``fix_trigger_states``, which did not
    contain F2C_FAIL, and a ``reset`` run then rewrote the whole table to
    TODO.  Measured on 016-json-fortran (build_jsonfortran/edd_loop.log):
    ``Marked 57 pipeline-failed files as F2C_FAIL`` and ``Converted: 4 / 59
    files have .cpp``, immediately followed by ``mode=reset: all 59 stems →
    TODO``, with no fix flow ever entered.

    So this runs between the conversion and the state load — the load is what
    erases the marks in ``reset`` mode.  Each stem goes through
    ``_run_fix`` → ``fix_flow`` (error-to-test → verify → commit → tdd →
    ``edd_reconvert``), carrying the pipeline's own error text for that stem
    so the agent gets a reason rather than the bare word "F2C_FAIL".

    The loop ends when no F2C_FAIL stem is left, when the remaining stems
    have spent ``max_fix_attempts``, or when a whole round converts nothing
    (no progress — the guarantee that it cannot spin), and it decides all
    three from the artifact: a stem has a ``.cpp`` or it does not.  It
    writes NO state — the conversion phase's one judgment (``f2c.run``'s
    overwrite, keyed on the same artifact) owns the marks, and it re-runs
    after every reconversion a src/-changing fix triggers.  So a stem is
    never promoted out of F2C_FAIL by the repair flow: what the table says
    is what ``.cpp`` exist.
    """
    if not ctx.fix:
        return NEXT
    if st.STATE_F2C_FAIL not in ctx.tuning.fix_trigger_states:
        log.action(f"F2C_FAIL not in edd.fix_trigger_states — "
                   f"{st.color_status(st.STATE_F2C_FAIL)} stems are left "
                   f"as they are", action=Action.WARN)
        return NEXT
    state = st.load_state(ctx.state_path)
    pending = [k for k, v in state.items() if v == st.STATE_F2C_FAIL]
    if not pending:
        return NEXT
    ctx.stem_status = dict(state)
    ctx.baseline = False
    ctx.log_path = f2c_mod.pipeline_log_path(ctx.cpp_candidates)
    errors = f2c_mod.parse_pipeline_errors(ctx.log_path)
    max_attempts = ctx.tuning.max_fix_attempts
    log.action(f"{len(pending)} stem(s) have no .cpp after the conversion — "
               f"entering the fix sub-process", action=Action.AGENT)
    failed = set(pending)
    while True:
        todo = [k for k in pending
                if not _translated(ctx, k)
                and ctx.fix_attempts.get(k, 0) < max_attempts]
        if not todo:
            break
        for key in todo:
            if _translated(ctx, key):
                continue
            errors = f2c_mod.parse_pipeline_errors(ctx.log_path)
            ctx.key = key
            ctx.stem = Path(key.split('/', 1)[1]).stem
            ctx.fail_status = st.STATE_F2C_FAIL
            ctx.fail_details = errors.get(f2c_mod.failure_key(key), '')
            sig = _run_fix(ctx)
            if sig == PAUSED:
                return PAUSED
            if sig == AGENT_FAILED:
                # Agent call failed: stop the whole scan now.  Never
                # dispatch another stem, never fall through to NEXT (which
                # would let the flow continue as though the scan finished).
                log.action(f"agent call failed at {key} — stopping the "
                           f"conversion repair scan", action=Action.FAIL)
                return AGENT_FAILED
        still = [k for k in todo if not _translated(ctx, k)]
        if len(still) == len(todo):
            log.action(f"no stem converted in this round — stopping with "
                       f"{len(still)} still "
                       f"{st.color_status(st.STATE_F2C_FAIL)}",
                       action=Action.WARN)
            break
        pending = still
    # The loop writes no state: F2C_FAIL is decided from the artifact alone
    # by the conversion phase (``f2c.translated``), and ``f2c.run`` overwrites
    # the whole table from it after every conversion — including the
    # reconversion a src/-changing fix triggers, which re-judges the stems
    # this loop just cycled.  So here it only reports what the artifact says;
    # writing a mark from the loop would be a second, disagreeing authority.
    left = sum(1 for k in failed
               if not f2c_mod.translated(ctx.cpp_candidates, k))
    log.action(f"conversion repair: {len(failed) - left} of {len(failed)} "
               f"stem(s) now have a .cpp, {left} left "
               f"{st.color_status(st.STATE_F2C_FAIL)}", action=Action.INFO)
    return NEXT


@register
def edd_f2c_failures_are_fatal(ctx) -> str:
    """STOP when the conversion could not translate a stem.

    A stem with no ``.cpp`` is not a detail to carry forward — the build
    names an object the conversion never produced, so every later stage
    fails on a file that does not exist.  Measured on 016-json-fortran
    (2026-10-08): the conversion left 18 of 59 files unconverted, the run
    printed ``F2C COMPLETE`` (OK) and ``mode=allcpp: all 59 stems → PASS``,
    and the failure surfaced as

        ninja: error: '.../curr/cpp_candidates/src/json_kinds.cpp'
        missing and no known rule to make it

    — a BUILD_FAIL in a file the conversion never produced.  The author read
    the F2C_FAIL count from the table on disk; the run never said it.

    This runs AFTER ``edd_fix_f2c_failures`` (so ``--fix`` gets its chance at
    every stem) and BEFORE ``edd_fix_build_failures`` / ``edd_load_state`` —
    the load is what rewrites every stem to PASS in ``allcpp`` mode, which is
    how the failure reached the build at all.  It applies in every mode: a
    partial tree cannot be the full-C++ baseline either.

    The marks are re-applied to the table before aborting.  ``f2c.run`` skips
    the marking when the pipeline is already done, and the load would erase
    them, so without this a rerun could see a clean table and proceed.
    """
    state = st.load_state(ctx.state_path)
    failed = sorted(k for k, v in state.items() if v == st.STATE_F2C_FAIL)
    if not failed:
        return NEXT
    log_conversion_failures(ctx.cpp_candidates, failed)
    # Restore the marks: the load would erase them, and a later run must
    # still see what this one could not convert.
    live = st.load_state(ctx.state_path)
    for key in failed:
        live[key] = st.STATE_F2C_FAIL
    ctx.stem_status = live
    ctx.save()
    return ABORT


def log_conversion_failures(cpp_candidates: Path, failed: list[str]) -> None:
    """Report an existing failure snapshot without changing the stem table."""
    errors = f2c_mod.parse_pipeline_errors(
        f2c_mod.pipeline_log_path(cpp_candidates))
    log.action(f"{len(failed)} stem(s) the conversion could not translate "
               f"({st.color_status(st.STATE_F2C_FAIL)}) — stopping before the "
               f"build, which can only fail on a missing translation unit:",
               action=Action.ERROR)
    for key in failed[:20]:
        reason = errors.get(f2c_mod.failure_key(key), '') or '(no reason)'
        log.action(f"  {key}: {reason.strip().splitlines()[0][:160]}",
                   action=Action.ERROR)
    if len(failed) > 20:
        log.action(f"  ... and {len(failed) - 20} more", action=Action.ERROR)


@register
def edd_fix_build_failures(ctx) -> str:
    """Phase ② of the fix flow: repair the WHOLE TREE built as C++.

    The fix flow is divided into three phases, in this order:

      ① F2C_FAIL  — ``edd_fix_f2c_failures``: stems the conversion could
                    not translate (no ``.cpp`` produced).
      ② BUILD_FAIL — this module: the all-stems-C++ build's COMPILE errors.
      ③ runtime   — the per-stem EDD loop (single-stem flip) or
                    find_bad_apples' bisect, for DIFF/TIMEOUT/CRASHED and
                    anything ① and ② left behind.

    Phase ② only makes sense ONCE every stem the conversion could produce
    has a ``.cpp`` — a missing one is a phase-① problem, and building
    without it would fail at CMake configure (``Cannot find source file``)
    rather than in the code under repair.  That is why it sits after
    ``edd_fix_f2c_failures`` and before the state load / first flip.

    The repair loop is NOT re-implemented here: it is
    ``full_cpp_sweep.sweep_all_cpp_to_build`` — the very function the
    standalone ``full_cpp_sweep.py`` CLI is a wrapper over — so the
    build→error-to-test→tdd→reconvert→rebuild cycle exists once.  This
    module owns the GATE only: which run may spend an agent (``--fix``)
    and which failure state triggers one (``BUILD_FAIL`` in
    ``edd.fix_trigger_states``) — the same two gates
    ``edd_fix_f2c_failures`` honours, read from the same tuning object.

    Phase ② repairs BUILD FAILURES ONLY.  The sweep's benchmark is opt-in
    through ``--benchmark``, and neither ``edd_loop`` nor ``find_bad_apples``
    has that flag (verified: their argparse has no such argument), so
    ``getattr(ctx.args, 'benchmark', False)`` is False here by construction —
    a successful compile IS the phase-② exit.  Do not give those entry points
    a ``--benchmark`` flag: it would silently move DIFF/TIMEOUT/CRASHED
    repair out of phase ③ (per-stem flip / bisect, which each stem's own
    evidence) and into this whole-tree phase.

    The sweep temporarily marks every stem PASS (that is what "build the
    whole tree as C++" means) and RESTORES the pre-sweep table when it
    ends, whatever the verdict: the state load / suspect selection that
    follows must see the real conversion state, never the all-PASS
    working table.

    The sweep runs UNBUDGETED here — until the tree builds — so the only
    ways out are a green build (SWEEP_PASS), the fix flow aborting
    (SWEEP_GIVEUP) and a round that changed nothing (SWEEP_NO_PROGRESS).
    It returns NEXT in every case, including the last two: whatever could
    not be built is still a BUILD_FAIL the per-stem phase can aim an agent
    at with that stem's own error text, exactly as phase ① hands the
    unrepaired F2C_FAIL stems over.  Handing over is the whole point of
    the phase split — phase ③ may repair what this whole-tree pass could
    not.
    """
    if not getattr(ctx, 'fix', False):
        return NEXT
    if st.STATE_BUILD not in ctx.tuning.fix_trigger_states:
        log.action(f"BUILD_FAIL not in edd.fix_trigger_states — "
                   f"{st.color_status(st.STATE_BUILD)} build repair skipped",
                   action=Action.WARN)
        return NEXT
    from full_cpp_sweep import SWEEP_AGENT_FAILED, SWEEP_PASS, sweep_all_cpp_to_build
    log.action("phase ② — BUILD_FAIL: building the whole tree as C++ and "
               "repairing compile errors (full_cpp_sweep)", action=Action.AGENT)
    outcome = sweep_all_cpp_to_build(ctx, all_pass=True, restore_state=True)
    # The sweep's fix flow runs with ctx.baseline=True (a virtual baseline
    # key, no concrete stem).  Clear it before the per-stem phase, which
    # sets its own baseline flag: a leaked True would send the NEXT stem's
    # error-to-test through the baseline template (edd_fix_f2c_failures
    # clears it for the same reason).
    ctx.baseline = False
    if outcome == PAUSED:
        return PAUSED
    if outcome == SWEEP_AGENT_FAILED:
        return AGENT_FAILED
    if outcome == SWEEP_PASS:
        log.action("phase ② — the whole tree builds (and benchmarks) as C++",
                   action=Action.OK)
    else:
        log.action(f"phase ② — build sweep ended '{outcome}'; the remaining "
                   f"BUILD_FAIL stems are left to the per-stem phase",
                   action=Action.WARN)
    return NEXT


@register
def edd_load_state(ctx) -> str:
    ctx.stem_status = st.load_state(ctx.state_path)
    _prune_units_the_corpus_does_not_own(ctx)
    is_allcpp = bool(ctx.args.all_cpp)
    is_dry_run = bool(getattr(ctx.args, 'dry_run', False))
    if is_allcpp:
        # mode=allcpp: a read-only full-C++ probe. Keep persisted stem_status
        # intact so Store never records fabricated PASS before build+bench run.
        ctx.all_cpp_probe = True
        log.action(f"mode=allcpp: probing all {len(ctx.stem_status)} stems as "
                   f"PASS in memory (persisted state unchanged)", action=Action.INFO)
    elif ctx.args.reset:
        n = st.reset_all(ctx.stem_status)
        log.action(f"mode=reset: all {n} stems → TODO", action=Action.INFO)
    elif ctx.args.retry:
        n = st.reset_retry(ctx.stem_status, ctx.tuning.retry_reset_states)
        log.action(f"mode=retry: reset {n} stems → TODO", action=Action.INFO)
    try:
        all_sources, stem_to_subdir = build_dependency_index(ctx)
    except ValueError as exc:
        log.action(f"module dependency analysis failed: {exc}",
                   action=Action.ERROR)
        return ABORT
    for src in all_sources:
        key = f"{stem_to_subdir[src]}/{src.name}"
        ctx.stem_status.setdefault(key, st.STATE_TODO)
    # build_dependency_index used the state before newly-discovered stems
    # were appended, so refresh the index once after the append.
    try:
        build_dependency_index(ctx)
    except ValueError as exc:
        log.action(f"module dependency analysis failed: {exc}",
                   action=Action.ERROR)
        return ABORT
    # Schedule in the SAME order find_bad_apples works in: dependency layers
    # first, then smallest source first inside a layer (shared via
    # dependency.layered_groups).  The EDD loop converts one stem at a time,
    # so this flat sequence IS its schedule — select_next_stem scans it and
    # takes the first ready stem.  Computed here rather than inside
    # build_dependency_index because that function is shared with
    # find_bad_apples, which does its own ordering and must not pay for a
    # per-file line count.
    ctx.stem_line_counts = dependency.build_line_counts(all_sources,
                                                        stem_to_subdir)
    ctx.dep_order = [k for _layer, keys in dependency.layered_groups(
        ctx.deps, None, ctx.stem_line_counts) for k in keys]
    # Keep the status map's own key order aligned with the schedule:
    # _eligible_key falls back to `list(stem_status)` when passed no
    # dep_order, and f2c_state.json is written in this order, so a reader of
    # the file sees the same sequence the loop works in.
    ctx.stem_status = {k: ctx.stem_status[k] for k in ctx.dep_order}
    if not is_allcpp and not is_dry_run:
        ctx.save()
    # Publish the progress page once, here: the artifacts (graph, page) are
    # static per run and the event stream is truncated by this call, so it
    # must not run per stem.  Failure to publish must never stop a run — the
    # page is an observer.
    try:
        _progress_publish(ctx)
    except Exception as exc:  # noqa: BLE001 — observability, not correctness
        log.action(f"progress page not published: {exc}", action=Action.WARN)
    log.action(f"EDD — {len(ctx.stem_status)} stems, "
               f"strategy={ctx.strategy}", action=Action.INFO)
    return NEXT


@register
def edd_ensure_origin(ctx) -> str:
    if not bench.ensure_origin(ctx, mode=ctx.args.mode, timeout=1800):
        return ABORT
    return NEXT


# ── baseline iteration ────────────────────────────────────────
@register
def bl_setup(ctx) -> str:
    is_allcpp = bool(getattr(getattr(ctx, 'args', None), 'all_cpp', False))
    n_pass = (
        len(ctx.stem_status)
        if is_allcpp
        else sum(1 for v in ctx.stem_status.values() if v == st.STATE_PASS)
    )
    log.step_header(st.color_status('baseline'))
    log.raw(f"    {ctx.stats_line()} stems")
    log.reset_step_ts()
    log.action(f"baseline build → purging {ctx.build_curr}",
               action=Action.PURGE)
    if ctx.build_curr.exists():
        shutil.rmtree(ctx.build_curr)
    reconcile.ensure_current(ctx)
    ctx.build_curr.mkdir(parents=True, exist_ok=True)
    ctx.builder._setup_build_dir(ctx.build_curr,
                                 cpp_candidates_dir=ctx.cpp_candidates)
    ctx.bl_n_pass = n_pass
    return NEXT


def _build_and_bench_allcpp(ctx, selection: dict):
    orig = ctx.stem_status
    ctx.stem_status = selection
    try:
        return build.build_and_bench(ctx)
    finally:
        ctx.stem_status = orig


@register
def bl_build_bench(ctx) -> str:
    if getattr(getattr(ctx, 'args', None), 'all_cpp', False) and ctx.bl_n_pass > 0:
        selection = {k: st.STATE_PASS for k in ctx.stem_status}
        ctx.bl_ok, ctx.bl_output, ctx.bl_fail_details, _b = \
            _build_and_bench_allcpp(ctx, selection)
    elif ctx.bl_n_pass == 0:
        ctx.bl_ok, fort_out = ctx.builder._build_fort(
            ctx.build_curr, ctx.args.jobs, ctx.fflags, clean=True)
        if ctx.bl_ok:
            # The plan resolves its OWN target: a product corpus's is the
            # product (declared in `target.dirs`, not `bin/`), a tree
            # corpus's is where its registrations live.  The
            # `<tree>/bin/<binary_name>` convention is a guess that is wrong
            # for both a library and a tree corpus — passing it as an
            # override replaced the plan's answer with that guess, and the
            # suite died on a path that does not exist.
            bench_out, bench_ok = bench.run_benchmark_suite(
                None, timeout=1800, cfg=ctx.cfg, origin_dir=ctx.origin_dir,
                build_dir=ctx.build_curr)
            ctx.bl_output = fort_out + '\n' + bench_out
            ctx.bl_fail_details = bench.extract_fail_details(bench_out,
                                                             bench_ok)
        else:
            ctx.bl_output = fort_out
            ctx.bl_fail_details = ''
    else:
        ctx.bl_ok, ctx.bl_output, ctx.bl_fail_details, _b = \
            build.build_and_bench(ctx)
    log.write_log(ctx.log_dir / 'baseline.log', ctx.bl_output)
    return NEXT


@register
def bl_classify(ctx) -> str:
    bc = count.BenchCounts.parse(ctx.bl_output)
    ctx.bl_bc = bc
    # Classify from fail_details + build status, NOT from counting markers in
    # the output text: a benchmark that errored out (e.g. missing baseline →
    # "ERROR: baseline directory not found" with no FAIL/CRASH/TIMEOUT lines)
    # would otherwise parse to all-zero counts and be judged PASS.  A baseline
    # that never really ran must not gate the loop as green.
    ctx.bl_status = decision.classify(ctx.bl_ok,
                                      getattr(ctx, 'bl_fail_details', ''), bc)
    bench_tag = bc.format(ctx.bl_status)
    log.action(f"baseline {st.color_status(ctx.bl_status)}",
               action=Action.INFO)
    if ctx.bl_status != st.STATE_BUILD:
        log.action(f"benchmark {bench_tag}", action=Action.INFO)
    log.action(f"log: {ctx.log_dir / 'baseline.log'}", action=Action.INFO)
    return NEXT


@register
def bl_apply(ctx) -> str:
    """Baseline is a status confirmation only: build + benchmark the
    current PASS set and report.  A non-PASS baseline aborts — it is NOT
    auto-fixed here (the full-C++ build sweep is a separate flow,
    scripts_v2/full_cpp_sweep.py; single-stem fixes still go through
    stem_apply_fail)."""
    status = ctx.bl_status
    if status != st.STATE_PASS:
        log.action(f"{C['red']}Baseline {st.color_status(status)} — "
                   f"aborting{C['reset']}", action=Action.INFO)
        return ABORT

    if getattr(getattr(ctx, 'args', None), 'all_cpp', False):
        # allcpp verified EVERY stem cleanly in build+bench — NOW persist PASS.
        for k in list(ctx.stem_status):
            ctx.stem_status[k] = st.STATE_PASS
        if not getattr(getattr(ctx, 'args', None), 'dry_run', False):
            ctx.save()
        log.action("allcpp baseline PASS — exiting", action=Action.INFO)
        return EXIT

    # baseline PASS
    if ctx.advance == 0:
        log.action("--advance=0 — baseline done, exiting",
                   action=Action.INFO)
        return EXIT
    if not decision.advance_next(
        ctx.stem_status, ctx.build_curr,
        dep_order=getattr(ctx, 'dep_order', None),
        deps=getattr(ctx, 'deps', None),
    ):
        _mark_unconvertible(ctx)
        log.action("All stems processed — exiting", action=Action.INFO)
        ctx.save()
        return EXIT
    ctx.save()
    if ctx.use_latest:
        _copy_curr_to_latest(ctx)
    return NEXT


def _run_fix(ctx) -> str:
    """Execute the fix sub-flow for the failing stem; sets ctx.fix_outcome."""
    from ..modules.error_to_test_mods import fix_flow
    from ..mod import AGENT_FAILED, run_flow
    log.action(f"Entrying fix sub-process — {ctx.key} ({ctx.fail_status})",
               action=Action.AGENT)
    ctx.fix_outcome = 'retry'
    sig = run_flow(ctx, fix_flow(ctx))
    if sig == AGENT_FAILED:
        # Agent call failed: stop the whole flow.  Never record a giveup
        # and never let the caller advance to the next stem.
        ctx.fix_outcome = AGENT_FAILED
        return sig
    if sig in (ABORT,):
        ctx.fix_outcome = 'giveup'
    return sig


# ── progress page ─────────────────────────────────────────────
def _progress_publish(ctx) -> None:
    """Write the progress page + graph + a fresh event stream and a
    baseline checkpoint (once a run).

    The EDD loop's "scope" is its whole stem population: PASS stems are the
    clean set, F2C_FAIL ones the bad set, everything else is still in flight
    and counts as suspect.  That is the same partition the bisect passes as
    clean/bad/suspect, expressed with the states this flow uses.
    """
    if getattr(ctx, 'deps', None) is None:
        return  # no dependency index: nothing to draw a layer grid from
    clean = [k for k, v in ctx.stem_status.items() if v == st.STATE_PASS]
    bad = [k for k, v in ctx.stem_status.items() if v == st.STATE_F2C_FAIL]
    suspect = [k for k, v in ctx.stem_status.items()
               if v not in (st.STATE_PASS, st.STATE_F2C_FAIL)]
    webprogress.publish_web(ctx, suspect=suspect, clean=clean, bad=bad)
    # The page's counters read the CHECKPOINT, and the only other writer is
    # _progress_stem — one per stem LANDED.  A run that starts with every stem
    # already PASS lands none, so without this the file never exists: the grid
    # paints every stem "pending" and the header reads clean 0 on a run that is
    # finished and green.  The baseline is a real state; snapshot it here.
    _progress_ckpt(ctx)


def _progress_stem(ctx) -> None:
    """Emit one ``batch`` event for the stem just landed.

    One stem per event, which the page renders as a first-class case — the
    EDD loop converts one at a time, so a "batch" of one IS the unit here.
    The outcome vocabulary is the page's: ``clean`` for PASS, ``bad`` for a
    terminal failure (F2C_FAIL, or the failure this pass just recorded).
    """
    if getattr(ctx, 'deps', None) is None:
        return
    layer_of, _groups = ctx.deps.conversion_layers()
    status = ctx.stem_status.get(ctx.key)
    outcome = ('clean' if status == st.STATE_PASS
               else 'bad' if status in st.ALL_FAILS
               else 'pending')
    webprogress.emit_event(ctx, webprogress.batch_event(
        ctx, [ctx.key], outcome, layer=layer_of.get(ctx.key)))
    _progress_ckpt(ctx)


def _progress_ckpt(ctx) -> None:
    """Refresh the checkpoint the page's counters read."""
    clean = [k for k, v in ctx.stem_status.items() if v == st.STATE_PASS]
    bad = [k for k, v in ctx.stem_status.items() if v in st.ALL_FAILS]
    suspect = [k for k in ctx.stem_status if k not in set(clean) | set(bad)]
    webprogress.write_ckpt(ctx, clean=clean, suspect=suspect, bad=bad)


# ── single-stem iteration ─────────────────────────────────────
def _mark_unconvertible(ctx) -> None:
    """Land the producers nothing can ever unblock, before the loop exits.

    Called when the scan finds no stem to convert.  A still-TODO MODULE
    producer at that point is waiting on consumers that are all settled and
    not all PASS — its module can never be replaced, so it stays Fortran.
    Recording F2C_FAIL (find_bad_apples' bad-apple state) says why the run
    stopped; leaving it TODO would look identical to "not reached yet".
    """
    marked = decision.unconvertible_producers(ctx.stem_status, ctx.deps)
    if not marked:
        return
    ctx.save()
    log.action(f"{len(marked)} producer stem(s) can never convert — their "
               f"consumers did not all PASS; left as "
               f"{st.color_status(st.STATE_F2C_FAIL)}", action=Action.WARN)
    for key in marked:
        log.raw(f"    {key}")


@register
def stem_select(ctx) -> str:
    if ctx.advance is not None and ctx.n_processed >= ctx.advance:
        log.action(f"--advance={ctx.advance} — processed "
                   f"{ctx.n_processed} stems, exiting", action=Action.INFO)
        return EXIT
    key = decision.select_next_stem(
        ctx.stem_status,
        dep_order=getattr(ctx, 'dep_order', None),
        deps=getattr(ctx, 'deps', None),
    )
    if key is None:
        _mark_unconvertible(ctx)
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
    log.raw(f"  {'─' * 56}")
    log.action(f"[{st.color_status(ctx.stem_status[ctx.key])}] {ctx.key} "
          f"({n_cpp} cpp, {n_f} f)", action=Action.STEM)
    return NEXT


@register
def stem_reconcile_setup(ctx) -> str:
    reconcile.ensure_current(ctx)
    if ctx.strategy == 'clean':
        if ctx.build_curr.exists():
            log.action(f"strategy=clean — purging {ctx.build_curr}",
                       action=Action.PURGE)
            shutil.rmtree(ctx.build_curr)
    elif ctx.use_latest and ctx.build_latest.exists() \
            and not ctx.build_curr.exists():
        log.action(f"copying {ctx.build_latest.name} → {ctx.build_curr.name} ...",
                   action=Action.BUILD)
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
        build.build_and_bench(ctx, keep_going=False)
    ctx.log_path = build.write_stem_log(ctx, ctx.key, ctx.output)
    ctx.n_processed += 1
    return NEXT


@register
def stem_classify(ctx) -> str:
    bc = count.BenchCounts.parse(ctx.output)
    ctx.stem_result = decision.classify(ctx.build_ok, ctx.fail_details, bc)
    _print_result(ctx, ctx.stem_result, ctx.bench_elapsed, ctx.log_path,
                  ctx.fail_details, bc)
    return NEXT


@register
def stem_apply_pass(ctx) -> str:
    ctx.stem_status[ctx.key] = st.STATE_PASS
    decision.advance_next(
        ctx.stem_status, ctx.build_curr,
        dep_order=getattr(ctx, 'dep_order', None),
        deps=getattr(ctx, 'deps', None),
    )
    ctx.save()
    log.action(f"{ctx.key} → {st.color_status(st.STATE_PASS)}",
               action=Action.VERIFY)
    log.raw(f"    {ctx.stats_line()}")  # stats after landing
    _progress_stem(ctx)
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
    log.action(f"{ctx.key} → {st.color_status(status)} — {ctx.fail_details[:60]}",
               action=Action.VERIFY)
    log.raw(f"    {ctx.stats_line()} {ctx.fail_details[:40]}")  # stats after landing
    if ctx.fix and status in ctx.tuning.fix_trigger_states:
        ctx.fail_status = status
        sig = _run_fix(ctx)
        if sig == PAUSED:
            return PAUSED
        if ctx.fix_outcome == AGENT_FAILED:
            # Agent call failed: stop the whole flow now.  Do not advance
            # to the next stem, do not save the stem as giveup, do not
            # re-queue it for retry.
            log.action(f"agent call failed — stopping the EDD flow at "
                       f"{ctx.key}", action=Action.FAIL)
            return AGENT_FAILED
        if ctx.fix_outcome == 'giveup':
            log.raw(f"    {ctx.key} stays {st.color_status(status)}")
            decision.advance_next(
                ctx.stem_status, ctx.build_curr,
                dep_order=getattr(ctx, 'dep_order', None),
                deps=getattr(ctx, 'deps', None),
            )
            ctx.save()
        elif ctx.fix_outcome == 'retry':
            ctx.stem_retry = True  # outer loop re-runs this stem
        # 'done' → stem kept WIP, outer loop re-runs it
    else:
        decision.advance_next(
            ctx.stem_status, ctx.build_curr,
            dep_order=getattr(ctx, 'dep_order', None),
            deps=getattr(ctx, 'deps', None),
        )
        ctx.save()
    # One event for the stem's terminal state this pass.  Emitted after every
    # branch so a fix that ends in 'retry'/'done' (stem still WIP, re-run next
    # iteration) reports 'pending' rather than a failure it did not land.
    _progress_stem(ctx)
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
    log.action(f"EDD loop complete: {st.color_status(st.STATE_PASS)} "
               f"{n_pass}, {n_fail} FAIL, {len(ctx.stem_status)} total",
               indent=0, action=Action.OK)
    if ctx.build_latest.exists():
        log.action(f"Latest: {ctx.build_latest}", action=Action.INFO)
    # Closing event: the page reads its TYPE to mark the run finished.
    try:
        if getattr(ctx, 'deps', None) is not None:
            webprogress.emit_event(ctx, {
                'type': 'report',
                'pass': n_pass,
                'fail': n_fail,
                'total': len(ctx.stem_status),
            })
    except Exception:  # noqa: BLE001 — observability, not correctness
        pass
    return NEXT


# ── flow factory ──────────────────────────────────────────────
def edd_flow(ctx) -> list:
    """Main EDD flow: setup → baseline/stem iteration loop → summary."""
    return [
        'edd_git_critical',
        'edd_prepare',
        'edd_setup_sources',
        # Pure-Fortran origin FIRST: its CMake configure generates the
        # project's auto-generated includes (MYSTRAN's
        # BUILD_INFO_GENERATED/STATIC_LICENSES .inc) into the origin
        # overlay, which the f2c include path references.  Converting
        # BEFORE the origin build leaves those includes missing on a fresh
        # (wiped) tree, failing any source that #includes them
        # (PRINT_BUILD_INFO) — a latent order bug only --fresh exposed.
        'edd_ensure_origin',
        # The plan comes from the reference build's compile database (when the
        # corpus declares one), so it is resolved HERE — after that build
        # produced it, before anything reads it.
        'edd_resolve_plan',
        'edd_ensure_candidates',
        # The fix flow's first two phases, in order, BEFORE the state load:
        # in reset mode that load rewrites every stem to TODO, so a repair
        # placed after it would never see an F2C_FAIL stem at all.
        #
        # ① F2C_FAIL — stems the conversion could not translate (no .cpp).
        'edd_fix_f2c_failures',
            # A stem with no .cpp cannot reach the build: the build names an
        # object the conversion never produced, so the failure would surface
        # as a missing-file ninja error and be reported as BUILD_FAIL.  The
        # gate runs after the fix flow above and before the build sweep and
        # the state load (which rewrites every stem to PASS in allcpp mode).
        'edd_f2c_failures_are_fatal',
        # ② BUILD_FAIL — the all-stems-C++ build's compile errors, repaired
        #    with full_cpp_sweep's own build→fix→rebuild loop.  It restores
        #    the conversion state before returning, so the load below reads
        #    the real table and not the all-PASS one the sweep needs.
        'edd_fix_build_failures',
        'edd_load_state',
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
