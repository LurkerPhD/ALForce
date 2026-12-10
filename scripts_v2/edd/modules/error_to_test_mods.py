"""Error-to-test flow modules (edd --fix): from a failing stem to a
committed gap test + tdd repair.  Reuses library functions from fix.py;
the flow (FIX_FLOW factory) is a composition of these module names.
"""


from git_utils import (git_config_user_name, git_head, git_is_ancestor,
                       git_log_authors, git_reset_mixed)

from .. import gap as gap_mod
from .. import todo_v2
from .. import verify
from ..config import PROJECT_ROOT
from ..fix import (et_task_prompt, _find_src_file,
                   _run_tdd)
from ..gitguard import (
    corpus_guard_paths, git_status_all, verify as gverify)
from alcorpora.verify import log
from alcorpora.verify.log import Action

from ..mod import ABORT, NEXT, PAUSED, PAUSE_EXIT_CODE, RETRY, register, run_flow
from ..pause import RepairCursor, checkpoint, requested
from .. import state as st


def not_et_done(ctx) -> bool:
    return not getattr(ctx, 'et_done', False)


def _landing_status(ctx) -> str | None:
    """The state the shared fix flow lands a stem in, by PHASE — or ``None``.

    The flow serves two phases.  The runtime phase lands ``WIP`` ("unverified
    work — re-verify next cycle"), which is its contract and stays.

    The F2C conversion phase keeps NO state while it runs: F2C_FAIL is not a
    transition the repair makes but a judgment over the whole corpus made
    once, after the conversion, from the artifact alone (``f2c.run``), so a
    landing step here returns ``None`` and writes nothing.  Landing a runtime
    state instead is what broke the invariant: on 016-json-fortran the repair
    promoted ``src/json_file_module.F90`` to WIP with no ``.cpp`` on disk, so
    the table read F2C_FAIL 0 while the build had no translation unit for it.
    """
    return (None if ctx.fail_status == st.STATE_F2C_FAIL
            else st.STATE_WIP)


def gap_prefix(ctx) -> str:
    """Prefix for gap tests created by THIS extraction session.

    The name after ``gap_`` is chosen by the agent from the reproduced
    error (never the stem); the script only recognizes the fixed prefix,
    so it can pick up the agent's files without knowing the name in
    advance.  Existing (tracked) tests are off-limits — see et_verify_a.
    """
    return 'gap_'


def gap_commit_message(test_name: str) -> str:
    """Git message for a gap-test commit, derived from the agent-chosen
    descriptive test name (gap_<cause> / test_gap_<cause>) — never the
    script preset stem, so e.g. a baseline failure does not commit as
    "gap: baseline — BUILD_FAIL".
    """
    cause = (test_name[len('test_gap_'):]
             if test_name.startswith('test_gap_')
             else test_name[len('gap_'):] if test_name.startswith('gap_')
             else test_name)
    return f"gap: {cause.replace('_', ' ')}"


# ── Hard guard: the Fortran reference must be buildable ───────
# The CMake/ninja build preprocesses every .f with `gfortran -cpp`, which
# treats `/*` as a C comment opener even inside fixed-form comment lines —
# a `/*` with no matching `*/` fails the whole Fortran build with
# "unterminated comment" (gap_blockdata_multiple_init: a provenance
# comment citing `dir/*.f`).  Legal Fortran never contains `/*` as a token
# sequence (`/` division followed by `*` is not a valid expression), so
# its presence is always a static defect.  A bare `*/` is harmless (gcc
# cpp tolerates it) and IS legal Fortran (e.g. a Hollerith DATA value
# `4H****`), so it is deliberately NOT scanned.
_FORTRAN_CPP_UNSAFE = (b'/*',)
_FORTRAN_EXTS = ('.f', '.f90')


def _gap_test_fortran_files(fmt: str, cpath: str) -> list:
    """All .f/.f90 sources of one extracted gap test.

    e2e_multi is a directory (scan recursively); e2e_single / codegen_check
    are single files.  unit tests have no Fortran sources.
    """
    root = PROJECT_ROOT
    if fmt == 'e2e_multi':
        d = root / cpath.rstrip('/')
        return sorted(p for p in d.rglob('*')
                      if p.suffix.lower() in _FORTRAN_EXTS)
    p = root / cpath
    if not p.exists():
        return []
    return [p] if p.suffix.lower() in _FORTRAN_EXTS else []


# ── modules ───────────────────────────────────────────────────
@register
def et_ctx_prepare(ctx) -> str:
    """Fix-attempt bookkeeping + context collection for one failing stem."""
    key = ctx.key
    n_attempts = ctx.fix_attempts.get(key, 0)
    if n_attempts >= ctx.tuning.max_fix_attempts:
        log.action(f"    auto-fix gave up after "
                   f"{ctx.tuning.max_fix_attempts} attempts — {key} stays "
                   f"{st.color_status(ctx.stem_status[key])}",
                   action=Action.WARN)
        ctx.fix_outcome = 'giveup'
        return NEXT
    ctx.fix_attempts[key] = n_attempts + 1
    ctx.src_before = __import__('git_utils',
                                fromlist=['snapshot_mtimes']).snapshot_mtimes(
        PROJECT_ROOT, 'src')
    ctx.head_before = git_head(PROJECT_ROOT)
    ctx.et_done = False
    ctx.verify_attempt = 0
    ctx.fix_outcome = 'retry'
    ctx.fail_summary = ctx.fail_details if ctx.fail_details else ctx.fail_status
    ctx.src_file = _find_src_file(ctx.cfg, ctx.stem) if not ctx.baseline else ''
    log.action(f"{key} ({ctx.fail_status}) attempt {n_attempts + 1}",
               action=Action.INFO)
    return NEXT


@register
def et_agent(ctx) -> str:
    log.action(f"Trigger edd-loop to extract mininum case for {ctx.key} "
               f"(attempt {getattr(ctx, 'verify_attempt', 0) + 1})",
               action=Action.AGENT)
    ctx.verify_attempt = getattr(ctx, 'verify_attempt', 0) + 1
    prompt = et_task_prompt(
        stem=ctx.stem, subdir=ctx.key.split('/', 1)[0],
        fail_summary=ctx.fail_summary[:200], src_file=ctx.src_file,
        build_log=ctx.log_path, baseline=bool(ctx.baseline))
    # The "previous cases deprecated, regenerate" note is meaningful only in
    # the per-stem flow, where a failed tdd phase discards the agent's test
    # and the next attempt must retry with a fresh approach.  In the baseline
    # flow each attempt may be a *different* root cause (the loop fixes one
    # bug, the next baseline build fails on another), so the note would
    # wrongly discredit valid prior cases — skip it there.
    if ctx.verify_attempt > 1 and not ctx.baseline:
        prompt = (f"**注意:这是你第{ctx.verify_attempt}次尝试,前面的案例已被弃用,"
                  f"请换一种思路重新生成。**\n\n" + prompt)
    from .. import agent as agent_mod
    from ..mod import AGENT_FAILED
    log_path = PROJECT_ROOT / 'edd_log' \
        / f"edd_{log.file_ts()}_{ctx.stem}.log"
    try:
        rc = agent_mod.run(prompt, f'error-to-test for {ctx.key}',
                           PROJECT_ROOT, agent=ctx.args.agent,
                           continue_session=False,
                           log_path=log_path)
    except agent_mod.AgentCallFailed as exc:
        log.action(f"agent call failed for {ctx.key} — stopping the whole flow: {exc}",
                   action=Action.FAIL)
        return AGENT_FAILED
    if rc != 0:
        log.action(f"agent call failed for {ctx.key} — stopping the whole flow: rc={rc}",
                   action=Action.FAIL)
        return AGENT_FAILED
    return NEXT


@register
def et_verify_a(ctx) -> str:
    """Agent must not touch protected paths; rollback + retry on violation.

    Tracked tests/ files are off-limits regardless of name: with the
    agent-chosen gap names the script can no longer distinguish "this
    stem's old gap test" from any other tracked test, so any
    modification/deletion of an existing test is a violation.  New tests
    are untracked files and are collected by et_collect_tests.
    """
    root = PROJECT_ROOT
    # Defense against the agent committing the gap test itself (observed:
    # SURFACE_FIT extraction loop — et_collect_tests only collects untracked
    # tests, so an agent-committed test was invisible and the loop retried
    # "第 N 次尝试" forever).  If HEAD moved while the agent ran, un-commit
    # back to the fix-attempt baseline with a MIXED reset: working-tree
    # content is preserved and the committed test files become untracked
    # again, so et_collect_tests collects them and et_commit commits them
    # with the script's /agent author.  The normal checks below then run on
    # the restored state (an agent that also touched src/ / tracked tests is
    # still caught and rolled back as before).
    head_now = git_head(root)
    if ctx.head_before and head_now and head_now != ctx.head_before:
        # Only un-commit when HEAD advanced linearly from the fix-attempt
        # baseline.  A non-ancestor relationship means the branch was
        # switched / rebased / force-pushed while the agent ran — resetting
        # to head_before would discard that (possibly deliberate) change of
        # base, so leave the working tree untouched and let the outer checks
        # / next attempt deal with it.
        if not git_is_ancestor(root, ctx.head_before, head_now):
            log.action(f"HEAD moved but {ctx.head_before[:8]} is not an "
                       f"ancestor of {head_now[:8]} (rebase/switch?) — "
                       f"leaving HEAD untouched",
                       action=Action.FAIL)
        else:
            # Commits added on top of head_before.  If every one carries the
            # script's "{user}/{agent}" author (et_commit / commit_src all
            # pass author=f"{user}/{agent}", e.g.
            # "Lurker/claude"), they are legitimate concurrent commits from
            # another job (e.g. a parallel tdd run), not the error-to-test
            # agent's unauthorized commit — do not reset them away.  Any
            # bare-author commit (plain "{user}", no "/") is the agent's own
            # commit and triggers the un-commit.
            authors = git_log_authors(root, ctx.head_before, head_now)
            if authors and all('/' in a for a in authors):
                log.action(f"HEAD advanced by script-authored commit(s) "
                           f"({', '.join(authors)}) — not an agent commit, "
                           f"leaving HEAD untouched", action=Action.WARN)
            else:
                log.action(f"agent moved git HEAD during extraction "
                           f"({head_now[:8]} → reset to {ctx.head_before[:8]}) — "
                           f"uncommitting so the gap test stays collectable",
                           action=Action.FAIL)
                git_reset_mixed(root, ctx.head_before)
    # The ACTIVE corpus's own roots, from its config — a corpus's source tree
    # and build tree are per-corpus (NASTRAN's is not MYSTRAN's), so the guard
    # derives them rather than naming one corpus.
    corpus_src, corpus_build = corpus_guard_paths(
        getattr(ctx, 'cfg', None), PROJECT_ROOT)
    gs = git_status_all(root, source_prefix=corpus_src,
                        build_prefix=corpus_build)
    t = gs['by_type']
    ok = True
    old_test_mods = (t['modified']['tests']['all']
                     + t['deleted']['tests']['all'])
    ok &= gverify(not old_test_mods,
                  f'Agent modified existing test files: {old_test_mods}',
                  root, 'tests',
                  ok_msg='Agent did not modify existing test files')
    src_mods = t['modified']['src']['all'] + t['untracked']['src']['all']
    ok &= gverify(not src_mods, f'Agent modified src/: {src_mods}', root, 'src',
                  ok_msg='Agent did not modify src/')
    corpus_mods = t['modified']['corpus'] + t['untracked']['corpus']
    ok &= gverify(not corpus_mods,
                  f'Agent modified the corpus source/build: {corpus_mods}',
                  root, corpus_src,
                  ok_msg='Agent did not modify the corpus source/build')
    src_bad = t['deleted']['src']['all'] + t['staged']['src']['all']
    ok &= gverify(not src_bad,
                  f'Agent changed src/ (deleted/staged): {src_bad}',
                  root, 'src',
                  ok_msg='Agent did not change src/ (deleted/staged)')
    if not ok:
        gap_mod.cleanup_invalid_tests(
            set(git_status_all(root)['by_type']['untracked']['tests']['all']))
        return RETRY
    return NEXT


@register
def et_collect_tests(ctx) -> str:
    """Classify the NEW tests/ files (untracked) into the format ladder.

    Only untracked files count as this session's gap tests: the agent
    creates them (name = gap_ + cause description), and any change to an
    existing tracked test was already rejected by et_verify_a.
    """
    root = PROJECT_ROOT
    gs = git_status_all(root)
    changed = set(gs['by_type']['untracked']['tests']['all'])
    ctx.et_tests = {}
    for t in sorted(changed):
        fmt, tname, cpath = gap_mod.classify_gap_test_path(t, gap_prefix(ctx))
        if fmt and tname:
            ctx.et_tests.setdefault(fmt, {})[tname] = cpath
    if not ctx.et_tests:
        log.action("No gap test files found under tests/", action=Action.WARN)
        gap_mod.cleanup_invalid_tests(
            set(git_status_all(root)['by_type']['untracked']['tests']['all']))
        return RETRY
    return NEXT


@register
def et_verify_structure(ctx) -> str:
    """Structural checks per format (e2e_multi needs CMakeLists/f2c_convert)."""
    ok = True
    for fmt in sorted(ctx.et_tests):
        for tn, cp in sorted(ctx.et_tests[fmt].items()):
            if fmt == 'e2e_multi':
                test_dir = PROJECT_ROOT / cp.rstrip('/')
                missing = [n for n in ('CMakeLists.txt', 'f2c_convert.txt')
                           if not (test_dir / n).exists()]
                if missing:
                    log.action(f"{cp} missing: {', '.join(missing)}",
                               action=Action.FAIL)
                    ok = False
    return NEXT if ok else RETRY


@register
def et_verify_fortran_safe(ctx) -> str:
    """Hard, agent-independent guard: the extracted gap test's Fortran
    sources must not contain byte sequences that break the ``gfortran
    -cpp`` preprocessing the CMake/ninja build runs on every .f.  Presence
    of ``/*``/``*/`` is a static defect — the case can never build as
    Fortran, so it is rejected before any test.py run.  This is code
    enforcement, not a prompt instruction: the agent cannot "verify" a
    case that statically cannot build."""
    ok = True
    for fmt in sorted(ctx.et_tests):
        for tn, cp in sorted(ctx.et_tests[fmt].items()):
            for f in _gap_test_fortran_files(fmt, cp):
                data = f.read_bytes()
                for bad in _FORTRAN_CPP_UNSAFE:
                    if bad in data:
                        log.action(f"{f}: contains {bad.decode()} — "
                                   f"breaks gfortran -cpp preprocessing "
                                   f"(Fortran reference cannot build)",
                                   action=Action.FAIL)
                        ok = False
    return NEXT if ok else RETRY


@register
def et_verify_fails(ctx) -> str:
    """The gap test must FAIL on alforce; its Fortran reference must run."""
    ok = True
    for fmt in sorted(ctx.et_tests):
        for tn, cp in sorted(ctx.et_tests[fmt].items()):
            log.action(f"    Verifying {tn} ({fmt}) ...", action=Action.INFO)
            if fmt == 'unit':
                fails = verify.verify_unit_test_fails(PROJECT_ROOT / cp)
            else:
                fails = verify.verify_test_fails(tn)
            if not gverify(fails, f'{fmt} test {tn} does not FAIL — '
                           f'invalid test case', PROJECT_ROOT,
                           ok_msg=f'{fmt} test {tn} FAILs on alforce '
                                  f'(expected) — valid gap test'):
                ok = False
                break
            if fmt in ('e2e_single', 'e2e_multi') \
                    and not gverify(verify.verify_test_passes_fortran(tn),
                                    f'Fortran binary not found for {tn}',
                                    PROJECT_ROOT,
                                    ok_msg=f'Fortran binary found for {tn}'):
                ok = False
                break
        if not ok:
            break
    return NEXT if ok else RETRY


@register
def et_commit(ctx) -> str:
    """Script-side commit of the gap test + todo_v2 registration."""
    root = PROJECT_ROOT
    commit_paths = sorted({cp for m in ctx.et_tests.values()
                           for cp in m.values()})
    from git_utils import git_commit
    me = git_config_user_name(root)
    from .. import agent as agent_mod
    first_fmt = sorted(ctx.et_tests)[0]
    first_test = sorted(ctx.et_tests[first_fmt])[0]
    msg = gap_commit_message(first_test)
    rc, out = git_commit(root, commit_paths, msg,
                         author=f"{me}/{agent_mod.agent_name(ctx.args.agent)}")
    if rc == 0:
        log.action(f"git commit gap test: {msg}", action=Action.COMMIT)
    else:
        log.action(f"git commit gap: {out[-200:]}", action=Action.WARN)
    # Register in todo_v2.yml (kind = gap format) for the tdd phase.
    #
    # The entry id MUST equal the real test name — tdd dispatches by it
    # (unit tests → tests/unit/<id>.py via unit_pytest; e2e tests → the
    # suite lookup in verify_regression).  A test file is globally unique,
    # so a same-id entry already in the table (done from an earlier fix
    # cycle, or open from an agent-ran test.py run) refers to the same
    # file: upsert overwrites it with this extraction's fresh state.
    # Historically this suffixed the id (gap_foo_2) on collision; that
    # was broken — the suffixed id is not a real suite name, incremental
    # sync drops it by id and et_verify_tdd (which looks up the id)
    # finds nothing, so the fix never lands (observed 2026-08-08:
    # gap_blockdata_multi_common_2 "not marked done after tdd").
    entry_id = first_test
    todo_v2.upsert_entry(root / 'todo_v2.yml', todo_v2.Entry(
        id=entry_id, status='open', kind=first_fmt, stem=ctx.stem,
        test='', fail_type=ctx.fail_status, configs=[],
        created=log.now_str()))
    log.action(f"registered todo entry {entry_id} ({first_fmt})",
               action=Action.INFO)
    ctx.et_done = True
    ctx.et_entry_id = entry_id
    ctx.et_gap_committed = rc == 0
    # The error-to-test agent's own report (conclusion=created/not_created)
    # must not shadow the tdd contract's exact-name lookup in tdd_log/ —
    # archive it before the tdd phase runs (see gap.archive_et_reports).
    gap_mod.archive_et_reports(root, entry_id)
    if rc == 0 and requested(ctx):
        return pause_repair(ctx, 'gap committed and registered')
    return NEXT


@register
def et_check_extracted(ctx) -> str:
    """Extraction failed after all verify retries: cleanup, land the stem in
    its phase's own state, and signal the outer loop to retry the stem
    (bounded by fix_attempts).  In the F2C phase there is no state to land —
    the flow writes nothing there."""
    if getattr(ctx, 'et_done', False):
        return NEXT
    root = PROJECT_ROOT
    gs = git_status_all(root)
    files = {f for f in gs['by_type']['untracked']['tests']['all']
             if gap_mod.is_gap_test_path(f, gap_prefix(ctx))}
    gap_mod.cleanup_invalid_tests(files)
    status = _landing_status(ctx)
    if status is None:
        log.action("error-to-test extraction failed — F2C phase keeps no "
                   "state; the conversion judgment marks the stem",
                   action=Action.FAIL)
    else:
        ctx.stem_status[ctx.key] = status
        ctx.save()
        log.action(f"error-to-test extraction failed — stem stays "
                   f"{st.color_status(status)}", action=Action.FAIL)
    ctx.fix_outcome = 'retry'
    return RETRY


@register
def et_tdd(ctx) -> str:
    """Run the tdd flow over the whole todo_v2.yml (clears every open
    entry, including the one just extracted — never scoped to a single
    entry name)."""
    if getattr(ctx, 'et_gap_committed', False) and requested(ctx):
        return pause_repair(ctx, 'before TDD dispatch')
    log.action("Trigger tdd-loop to fix all open stem in todo_v2.yml ...",
               action=Action.AGENT)
    rc = _run_tdd(ctx)
    if rc == PAUSE_EXIT_CODE:
        return pause_repair(ctx, 'TDD commit saved')
    from ..mod import AGENT_FAILED, AGENT_EXIT_CODE
    if rc == AGENT_EXIT_CODE:
        # The nested TDD run stopped on an agent call failure.
        # This is NOT a retryable tdd failure and NOT a giveup: propagate
        # the dedicated signal so the outer flow stops cleanly.
        log.action(f"tdd_loop.py exited {rc} (agent call failed) — "
                   f"stopping the whole flow", action=Action.FAIL)
        return AGENT_FAILED
    if rc != 0:
        log.action(f"tdd_loop.py exited {rc}", action=Action.FAIL)
        ctx.fix_outcome = 'retry'
        return RETRY
    return NEXT


@register
def et_verify_tdd(ctx) -> str:
    """After tdd: tests/ untouched and the todo entry marked done."""
    root = PROJECT_ROOT
    gs = git_status_all(root)
    tests_dirty = (gs['by_type']['modified']['tests']['all']
                   + gs['by_type']['untracked']['tests']['all']
                   + gs['by_type']['deleted']['tests']['all'])
    if not gverify(not tests_dirty, f'tdd_loop modified tests/: {tests_dirty[:10]}',
                   root, 'tests',
                   ok_msg='tdd_loop did not modify tests/'):
        ctx.fix_outcome = 'retry'
        return RETRY
    try:
        entries = todo_v2.parse(root / 'todo_v2.yml')
        entry = next((e for e in entries if e.id == ctx.et_entry_id), None)
        done = entry is not None and entry.status == 'done'
    except todo_v2.TodoFormatError:
        done = False
    if not gverify(done, f'todo entry {ctx.et_entry_id} not marked done '
                   f'after tdd', root,
                   ok_msg=f'todo entry {ctx.et_entry_id} marked done '
                          f'after tdd'):
        ctx.fix_outcome = 'retry'
        return RETRY
    return NEXT


@register
def edd_reconvert(ctx) -> str:
    """Reconvert all PASS+WIP stems when src/ changed during the fix.

    Routes through ``reconcile.ensure_current`` — the single reconvert
    choke point — so the fix flow prints the same timestamped ``[F2C]``
    line as every other reconvert trigger.  ``ensure_current`` first
    checks missing/stale itself: when the fix did not change src/ it
    recomputes the same mtime comparison and correctly skips (the fix
    flow's own snapshot check is kept only to avoid re-running the
    pipeline's expensive staleness scan on the obvious no-op).
    """
    from git_utils import snapshot_mtimes
    src_after = snapshot_mtimes(PROJECT_ROOT, 'src')
    if src_after == getattr(ctx, 'src_before', {}):
        log.action("    src/ unchanged — skipping reconvert",
                   action=Action.INFO)
        return NEXT
    from .. import reconcile
    reconcile.ensure_current(ctx)
    return NEXT


@register
def stem_keep_wip(ctx) -> str:
    """Keep the stem in its phase's own state for the next cycle.

    Runtime phase: ``WIP`` — the fixed stem is unverified work the EDD loop
    re-verifies.  F2C phase: nothing is written at all; whether the stem
    converted is decided from its ``.cpp`` by the conversion phase's own
    judgment after the conversion (see :func:`_landing_status`).
    """
    status = _landing_status(ctx)
    stem = Path(ctx.key.split('/', 1)[1]).stem
    (ctx.build_curr / ctx.key.split('/', 1)[0] / f'{stem}.o').unlink(
        missing_ok=True)
    if status is None:
        log.action(f"Stem {ctx.key}: F2C phase keeps no state (the "
                   f"conversion judgment marks it)", action=Action.INFO)
    elif ctx.key != st.BASELINE_KEY:
        ctx.stem_status[ctx.key] = status
        ctx.save()
        log.action(f"Stem {ctx.key} kept as WIP for re-verification",
                   action=Action.OK)
    ctx.fix_outcome = 'done'
    return NEXT


from pathlib import Path  # noqa: E402


def pause_repair(ctx, boundary: str) -> str:
    """Preserve the already-extracted gap before returning to the top level."""
    ctx.pause.save_repair(RepairCursor(
        head=git_head(PROJECT_ROOT), mode=ctx.args.mode, key=ctx.key,
        stem=ctx.stem, baseline=bool(ctx.baseline), fail_status=ctx.fail_status,
        entry_id=ctx.et_entry_id,
    ))
    log.action(f'EDD pause checkpoint: {boundary} ({ctx.et_entry_id})',
               action=Action.INFO)
    return PAUSED


def _repair_tail() -> list[str]:
    return ['et_tdd', 'et_verify_tdd', 'edd_reconvert', 'stem_keep_wip']


@register
def edd_resume_repair(ctx) -> str:
    """Resume the tail of a committed repair without sending a new extraction."""
    control = getattr(ctx, 'pause', None)
    if control is None:
        return NEXT
    try:
        cursor = control.read_repair()
    except (ValueError, TypeError) as exc:
        log.action(f'Cannot read paused repair: {exc}', action=Action.ERROR)
        return ABORT
    if cursor is None:
        return NEXT
    if cursor.head != git_head(PROJECT_ROOT) or cursor.mode != ctx.args.mode:
        log.action('Paused repair requires the original HEAD and build mode',
                   action=Action.ERROR)
        return ABORT
    ctx.key = cursor.key
    ctx.stem = cursor.stem
    ctx.baseline = cursor.baseline
    ctx.fail_status = cursor.fail_status
    ctx.et_entry_id = cursor.entry_id
    ctx.et_gap_committed = True
    # A resumed repair may already have committed its source changes. Let the
    # candidate freshness authority decide whether anything needs rebuilding.
    ctx.src_before = None
    ctx.stem_status = st.load_state(ctx.state_path)
    sig = run_flow(ctx, _repair_tail())
    ctx.baseline = False
    if sig == RETRY:
        log.action(f'Paused repair {cursor.entry_id} did not finish; '
                   'the checkpoint was retained', action=Action.ERROR)
        return ABORT
    if sig != NEXT:
        return sig
    control.finish_repair()
    return checkpoint(ctx, 'repair reconverted and state saved')


@register
def edd_after_repair(ctx) -> str:
    return checkpoint(ctx, 'repair reconverted and state saved')


# ── flow factory ──────────────────────────────────────────────
def fix_flow(ctx) -> list:
    """Fix flow: error-to-test (bounded verify retries) → tdd → reconvert.

    *ctx* carries the failing stem (key/stem/fail_status/fail_details/
    log_path/baseline).  fix_outcome ∈ {'done','retry','giveup'} is set on
    ctx for the caller (stem_apply_fail).
    """
    return [
        'et_ctx_prepare',
        {'loop': 'extract_loop',
         'cond': not_et_done,
         'max_iter': ctx.tuning.max_verify_retries,
         'body': [
             'et_agent',
             'et_verify_a',
             'et_collect_tests',
             'et_verify_structure',
             'et_verify_fortran_safe',
             'et_verify_fails',
             'et_commit',
         ]},
        'et_check_extracted',
        *_repair_tail(),
        'edd_after_repair',
    ]
