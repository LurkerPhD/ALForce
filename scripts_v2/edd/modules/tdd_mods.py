"""TDD flow modules: every step of the deterministic fix loop as an
atomic, registered module.  The flow itself (TDD_FLOW factory) is just an
ordering of these names — reorder/replace to change the flow.
"""


from __future__ import annotations

import inspect
from pathlib import Path

from git_utils import git_config_user_name, git_head

from .. import agent as agent_mod
from .. import report as report_mod
from .. import runner
from .. import todo_v2
from .. import verify

from ..gitguard import git_status_all
from alcorpora.verify import log
from alcorpora.verify.log import Action
from alcorpora.verify.log import C, ts
from ..mod import NEXT, RETRY, EXIT, ABORT, AGENT_FAILED, register
from ..tdd import build_task, commit_src as _commit_src, git_guard_check, \
    tests_snapshot, new_test_files

# ── conditions / selectors (for Loop / Branch nodes) ──────────
def _call_with_optional_tests_root(fn, tests_root: Path | None):
    """Invoke *fn* passing ``tests_root`` when provided and accepted (keeps 0-arg test mocks working)."""
    if tests_root is not None:
        import inspect
        try:
            sig = inspect.signature(fn)
        except (TypeError, ValueError):
            sig = None
        if sig is not None and 'tests_root' in sig.parameters:
            return fn(tests_root=tests_root)
    return fn()


def dispatchable_open_entries(
    entries,
    *,
    tests_root: Path | None = None,
) -> list[todo_v2.Entry]:
    """Return all open entries eligible for TDD dispatch in queue order.

    Excludes ``FORTRAN_BUILD_FAIL``, entries whose test no longer exists, and
    entries whose every remaining failing config is blacklisted.
    """
    known = set(_call_with_optional_tests_root(runner.discover_tests, tests_root))
    blacklist = _call_with_optional_tests_root(runner.load_blacklist, tests_root)
    # Per-config blacklist: a config's compiler group is the authority on
    # whether THAT config of THIS test is untouchable.  A test listed under
    # 'gfortran' is SKIPped on gfortran configs; under 'ifort' on ifort
    # configs.  An entry is only undispatchable when EVERY remaining
    # failing config's compiler blacklist contains the test — a real DIFF
    # on a non-blacklisted config must still reach the agent.  (The
    # historical union-of-all-groups check wrongly skipped entries that
    # were blacklisted on one compiler while genuinely failing on another.)
    bl = blacklist or {}
    bl_by_compiler = {
        fc: set(group) for fc, group in bl.items()
        if fc in ('gfortran', 'ifort')}
    bl_i4 = set(bl.get('i4', ()))
    bl_i8 = set(bl.get('i8', ()))
    out: list[todo_v2.Entry] = []
    for e in entries:
        if e.status == 'open' \
                and e.fail_type != runner.FORTRAN_BUILD_FAIL \
                and (e.kind not in todo_v2.MANAGED_KINDS
                     or (e.test or e.id) in known):
            test = e.test or e.id
            # A config is unreachable when its compiler's or width's
            # blacklist group lists this test.  Skip only when EVERY remaining
            # failing config is unreachable — otherwise the entry is fixable
            # and must be dispatched (regressions included).
            unreachable = [
                cfg for cfg in e.configs
                if test in bl_by_compiler.get(_compiler(cfg), set())
                or (cfg.startswith('i4_') and test in bl_i4)
                or (cfg.startswith('i8_') and test in bl_i8)
            ]
            if e.configs and len(unreachable) == len(e.configs):
                continue
            out.append(e)
    return out


def _dispatchable_open(
    entries,
    *,
    tests_root: Path | None = None,
) -> todo_v2.Entry | None:
    """First open entry the TDD loop may dispatch.

    Two entry classes can never be fixed by a src/ change and must never
    reach the agent — dispatching them would retry forever:

    - FORTRAN_BUILD_FAIL: the Fortran reference cannot build, so there is
      no baseline to compare against (the failure lives outside alforce).
      Extraction rejects them (edd/verify.py::verify_test_fails) and the
      TDD loop skips them the same way.
    - blacklisted tests: the runner SKIPs their configs unconditionally,
      so verify_regression (all PASS) can never pass — dispatching one
      would retry the agent forever (the sizeRev incident: 2 SKIP + 2
      PASS → "still failing" on every loop).  Same class as
      FORTRAN_BUILD_FAIL: unreachable by any src/ change.
    - stale entries whose test no longer exists: the suite answers
      NOT_FOUND no matter what src/ does.  They are left behind when an
      invalid gap test is removed from tests/ (e.g. the
      gap_blockdata_multiple_init_2 baseline entry still pointed at a
      deleted test) — same class as FORTRAN_BUILD_FAIL, same skip.
      Human-managed kinds (requirement) are never checked against the
      suite; their test field is not a discoverable test name.
    """
    ready = dispatchable_open_entries(entries, tests_root=tests_root)
    return ready[0] if ready else None


def _compiler(cfg: str) -> str:
    """Extract the compiler from a config name ('i4_gfortran' → 'gfortran')."""
    return cfg.rsplit('_', 1)[-1]


def has_open_entry(ctx) -> bool:
    """Loop condition: re-read the todo table each time (no snapshot) and
    continue while any DISPATCHABLE entry is open.  This is the ONLY end
    condition of the TDD loop — it runs until the table has no open
    entries left."""
    try:
        return _dispatchable_open(todo_v2.parse(ctx.todo_path)) is not None
    except todo_v2.TodoFormatError:
        return False


def focus_still_open(ctx) -> bool:
    """Focus-mode loop condition: re-read the todo table each time (no
    snapshot) and continue while the named entry is open."""
    try:
        entries = todo_v2.parse(ctx.todo_path)
    except todo_v2.TodoFormatError:
        return False
    return any(e.id == ctx.args.entry and e.status == 'open'
               for e in entries)


def entry_kind(ctx) -> str:
    return 'unit' if ctx.entry.kind in ('unit', 'unit_test') else 'default'


# ── modules ───────────────────────────────────────────────────
@register
def todo_parse(ctx) -> str:
    """Validate the todo file format; each later module re-reads it fresh
    (no state snapshot)."""
    try:
        todo_v2.parse(ctx.todo_path)
        return NEXT
    except todo_v2.TodoFormatError as e:
        log.action(f"Invalid todo entry: {e}", action=Action.ERROR)
        return ABORT


@register
def todo_next_entry(ctx) -> str:
    entries = todo_v2.parse(ctx.todo_path)  # fresh — no state snapshot
    entry = _dispatchable_open(entries)
    if entry is None:
        log.action(f"待修队列已无 open 条目{C['reset']}",
                   action=Action.OK)
        return EXIT
    if entry.kind == 'requirement':
        log.action(f"{entry.id} 是 requirement,"
                   f"需人工确认后标记 done{C['reset']}", action=Action.WARN)
        return EXIT
    ctx.entry = entry
    print(f"\n{'=' * 60}\n    [{ts()}] TDD — {entry.id}\n{'=' * 60}")
    return NEXT


@register
def todo_focus_entry(ctx) -> str:
    """Focus mode: pick the exact entry named by --entry."""
    entries = todo_v2.parse(ctx.todo_path)
    entry = next((e for e in entries if e.id == ctx.args.entry), None)
    if entry is None:
        log.action(f"{ctx.args.entry}", action=Action.ERROR)
        return ABORT
    if entry.status != 'open':
        log.action(f"条目 {entry.id} 状态 = {entry.status},无需处理",
                   indent=0, action=Action.INFO)
        return EXIT
    ctx.entry = entry
    print(f"\n{'=' * 60}\n    [{ts()}] TDD — {entry.id}\n{'=' * 60}")
    return NEXT


@register
def agent_tdd_task(ctx) -> str:
    ctx.head_before = git_head(ctx.root)
    # Snapshot tests/ BEFORE the agent runs: a test file absent from it and
    # present afterwards was created by this attempt.  Needed to tell this
    # attempt's new tests from files that were already untracked (another
    # stem's work, a human's WIP) — the round must stop on the former and
    # never touch the latter.
    ctx.tests_before = tests_snapshot(ctx.root)
    log_path = ctx.root / 'tdd_log' \
        / f"tdd_{log.file_ts()}_{ctx.entry.id}.log"
    try:
        run_kwargs = (
            {'role': 'tdd'}
            if 'role' in inspect.signature(agent_mod.run).parameters
            else {}
        )
        rc = agent_mod.run(build_task(ctx.entry, ctx.root),
                           f'tdd fix {ctx.entry.id}', ctx.root,
                           agent=getattr(ctx.args, 'agent', None),
                           continue_session=False,
                           log_path=log_path,
                           **run_kwargs)
    except agent_mod.AgentCallFailed as exc:
        return _agent_failed(ctx, exc)
    if rc != 0:
        return _agent_failed(ctx, f'rc={rc}')
    return NEXT


def _agent_failed(ctx, reason) -> str:
    """Preserve the candidate, but don't accept a done flag set before the call failed."""
    log.action(f"agent call failed for {ctx.entry.id} — stopping the whole flow: "
               f"{reason}", action=Action.FAIL)
    try:
        current = next((e for e in todo_v2.parse(ctx.todo_path)
                        if e.id == ctx.entry.id), None)
        if current is not None and current.status == 'done':
            todo_v2.mark_reopen(ctx.todo_path, ctx.entry.id)
    except (OSError, todo_v2.TodoFormatError) as exc:
        log.action(f"could not check incomplete entry {ctx.entry.id}: {exc}", action=Action.WARN)
    return AGENT_FAILED


def _retry_reopen(ctx) -> str:
    """Return RETRY after forcing the current entry back to ``open``.

    The agent is allowed to run ``test.py`` while fixing, and that run's
    incremental sync can flip the entry to ``done`` before the flow's own
    full-regression gate runs.  If a pre-gate check then fails and we
    return RETRY, the outer loop re-reads the table, sees the entry
    already ``done``, and EXITs — skipping ``commit_src`` and leaving
    src/ dirty.  Re-opening the entry guarantees the retry re-selects it
    and the flow reaches ``commit_src``.
    """
    try:
        todo_v2.mark_reopen(ctx.todo_path, ctx.entry.id)
    except todo_v2.TodoFormatError:
        pass  # entry no longer in the table — nothing to reopen
    return RETRY


@register
def check_report_contract(ctx) -> str:
    rpath = report_mod.report_path(ctx.root, ctx.entry.id)
    rep, errs = report_mod.validate_report_file(rpath, ctx.entry.id,
                                                root=ctx.root)
    if errs:
        # A `fixed` report with an empty files_changed means the agent
        # VERIFIED an already-working test and changed nothing.  Whether
        # the test really passes is judged by verify_regression below (it
        # runs the test on all 4 configs, FAIL → _retry_reopen) — NOT by
        # git history.  Querying git for a ``fix: <entry>`` commit is
        # fragile: a *_variant entry legitimately shares its base entry's
        # fix commit, so the query misses and the entry loops forever
        # (observed: gap_read_1x_skip_all_specs_variant).  Accept the
        # empty list here; verify_regression is the source of truth.
        # Mark verify_only so check_git_guard does not reject the run for
        # having produced no src/ change.
        if (rep and rep.get('conclusion') == 'fixed'
                and 'files_changed must be a non-empty list' in errs):
            ctx.verify_only = True
            log.action(f"{ctx.entry.id} verify-only run — empty "
                       f"files_changed accepted, verifying via tests",
                       action=Action.OK)
        else:
            for e in errs:
                log.action(f"{e}", action=Action.FAIL)
            return _retry_reopen(ctx)   # no valid report — entry stays open, retry
    if rep['conclusion'] == 'need_help':
        # The fixer declared the committed test case itself is broken
        # (build config / infra) — outside the reach of any src/ fix.
        # Blindly retrying the FIXER burns agent cycles forever (the
        # incident: a fixer improvised by editing the tracked test and hit
        # the git guard).  The flow must NEVER add a skip (user rule).
        #
        # Instead of leaving the entry open for a human, automatically
        # dispatch the repair-test-case skill: a second agent run that
        # repairs ONLY the test infra (per the skill), verifies the test
        # still FAILs for the intended reason, and leaves the entry OPEN
        # for the main loop's next iteration to re-dispatch the real fix.
        #
        # The fixer may have BOTH fixed src/ AND found a test-infra defect.
        # These are different situations with different dispositions:
        #
        #   A. src/ NOT fixed (no verification PASS): the attempt is
        #      abandoned — roll back its uncommitted edits, repair the
        #      infra, then RETRY a fresh src/ fix (current behavior).
        #   B. src/ fixed AND verified (a verification PASS exists): the
        #      src/ fix is good and must NOT be thrown away — commit it
        #      now, repair the infra, then verify within THIS round
        #      (return NEXT, not RETRY) so the entry completes in one
        #      TDD pass with a clean workspace at the end.
        #
        # The old code always rolled back src/ edits, so a fixer that
        # correctly fixed src/ but hit a genuine infra defect lost its
        # fix every round — the entry looped forever: fix → need_help →
        # rollback → fix → need_help … (observed 2026-08-29:
        # gap_preproc_include_buildtime_inc, 3+ cycles).
        gs = git_status_all(ctx.root)
        src_dirty = (gs['by_type']['modified']['src']['all']
                     + gs['by_type']['deleted']['src']['all'])
        # src_fixed is decided by whether the fixer actually produced
        # commit-able src/ changes — NOT by the verification array (which
        # the report may carry even for a genuinely broken infra case).
        # If there are real src/ edits, keep them: commit now so the
        # repair and re-verification see a clean workspace, and the entry
        # completes in this round (return NEXT below).
        src_fixed = bool(src_dirty)
        if src_fixed:
            # Marked so check_git_guard skips this entry: the verified src/
            # fix is already committed, and a guard that requires dirty src/
            # would misjudge the clean workspace as "no change".
            ctx.need_help_src_fixed = True
            log.action("need_help but src/ has real edits — committing src/ "
                       "to preserve the fix", action=Action.OK)
            ctx.report = rep
            me = git_config_user_name(ctx.root)
            agent_name = agent_mod.agent_name(getattr(ctx.args, 'agent', None), role='tdd')
            committed = _commit_src(ctx.root, ctx.entry,
                                    f"{me}/{agent_name}",
                                    files_changed=rep.get('files_changed'))
            if committed:
                report_mod.remove_report(ctx.root, ctx.entry.id)
        # tests/ edits are the repair's job, never the fixer's — roll back
        # any the fixer left, so the repair starts from a clean transaction.
        dirty = (gs['by_type']['modified']['tests']['all']
                 + gs['by_type']['deleted']['tests']['all'])
        if dirty:
            log.action(f"need_help with uncommitted tests/ edits — restoring "
                       f"{dirty[:10]}", action=Action.WARN)
            from git_utils import git_checkout
            git_checkout(ctx.root, dirty)
        # Dispatch the repair-test-case skill as a separate agent run.
        skill_path = ctx.root / '.github' / 'skills' \
            / 'repair-test-case' / 'SKILL.md'
        try:
            skill_doc = skill_path.read_text(encoding='utf-8')
        except OSError:
            log.action(f"repair-test-case SKILL.md missing — leaving "
                       f"{ctx.entry.id} OPEN for manual repair",
                       action=Action.WARN)
            return EXIT
        prompt = (
            f"Repair the test case for entry {ctx.entry.id} following the "
            f"repair-test-case skill below. The fixer reported "
            f"conclusion=need_help; read tdd_log/{ctx.entry.id}_report.json "
            f"and the newest tdd_log/tdd_*_{ctx.entry.id}.log for the "
            f"root cause. Repair ONLY the test infra (never src/, never "
            f"weaken the test), verify the test still FAILs for the "
            f"intended reason, then commit ONLY the repaired test file(s) "
            f"as: git commit -m \"test: {ctx.entry.id} — test-infra fix\" "
            f"(English message, no src/ files, no .mod artifacts). Do NOT "
            f"mark skip, do NOT touch the todo table.\n\n"
            f"===== repair-test-case SKILL.md =====\n{skill_doc}"
        )
        try:
            repair_kwargs = (
                {'role': 'repair_test_case'}
                if 'role' in inspect.signature(agent_mod.run).parameters
                else {}
            )
            rc = agent_mod.run(prompt, f'repair test case {ctx.entry.id}',
                               ctx.root, agent=getattr(ctx.args, 'agent', None),
                               continue_session=False,
                               log_path=ctx.root / 'tdd_log' / (
                                   f"tdd_{log.file_ts()}_"
                                   f"repair_{ctx.entry.id}.log"),
                               **repair_kwargs)
        except agent_mod.AgentCallFailed as exc:
            return _agent_failed(ctx, exc)
        if rc != 0:
            return _agent_failed(ctx, f'repair rc={rc}')
        if src_fixed:
            # The src/ fix was verified and already committed above; the
            # infra is now repaired.  Verify the entry in THIS round
            # (return NEXT → verify_regression → commit_src[no-op])
            # instead of RETRYing a whole new round —
            # a fresh round would re-run agent_tdd_task on an already-fixed
            # src/ (waste) or, before the fix, re-roll it back.
            log.action(f"repair-test-case finished for {ctx.entry.id} — "
                       f"src/ fix preserved, verifying in this round",
                       action=Action.OK)
            ctx.report = rep
            return NEXT
        # RETRY restarts the loop body: the entry is re-picked (still
        # open), agent_tdd_task re-records head_before (absorbing the
        # repair commit), and the real src/ fix runs with the repaired
        # test.  The repair commit is therefore never misread by
        # check_git_guard.
        log.action(f"repair-test-case finished for {ctx.entry.id} — "
                   f"restarting loop to re-dispatch the real fix",
                   action=Action.OK)
        return RETRY
    if rep['conclusion'] != 'fixed':
        log.action(f"conclusion={rep['conclusion']} "
                   f"— not fixed, entry stays open", action=Action.WARN)
        return _retry_reopen(ctx)
    ctx.report = rep
    return NEXT


def src_rollback_plan(dirty: list[str],
                      declared: list[str] | None) -> tuple[list[str], list[str]]:
    """Which dirty ``src/`` files an abandoned attempt may roll back.

    Returns ``(rollback, foreign)``.  Only a file the attempt DECLARED may be
    rolled back; anything else is somebody else's uncommitted work and is
    returned as *foreign* so the caller can refuse rather than discard it.

    No declaration (``None`` or empty) means nothing may be rolled back —
    the conservative reading, because a file that cannot be attributed to
    this attempt cannot be shown to be its leftover.

    This exists because the give-up branch used to roll back every dirty file
    under ``src/``: measured on 016-json-fortran, a verified fix whose commit
    the layer-architecture hook refused (``commit_src`` only warns and
    continues) was destroyed twelve minutes later by the next stem's
    abandoned attempt.  ``git_checkout`` on unattributed files is data loss.
    """
    dirty = list(dirty or ())
    if not declared:
        return [], dirty
    declared = set(declared)
    return ([f for f in dirty if f in declared],
            [f for f in dirty if f not in declared])


@register
def check_new_tests(ctx) -> str:
    """Stop the round if this attempt created any tests/ file.

    Runs straight after ``agent_tdd_task`` and BEFORE ``check_report_contract``
    — which can commit (need_help with a verified src/ fix) and dispatch the
    repair agent.  Encoding the tests/-only rule here, ahead of either, is
    what keeps a newly added test from riding into a commit staged by the
    agent (``git commit`` would otherwise take the whole index) or being
    committed by the need_help path.

    The normal fixer only edits ``src/``; it may use temporary probes, but
    a probe left under ``tests/`` (untracked or staged) is not collected,
    not committed, and not turned into a later entry's variant.  The round
    stops here — the new files are PRESERVED for a human to triage (never
    deleted, never ``git clean``'d), this attempt's src/ edit is left
    uncommitted, and the entry is reopened if the agent's own run had
    prematurely marked it done.  A file that was already there before the
    attempt is untouched.

    Returns NEXT when the attempt created no tests/ file, else EXIT.
    """
    path = getattr(ctx, 'tests_before', None)
    if path is None:
        return NEXT   # no snapshot (older caller / unit test of one module)
    created = new_test_files(ctx.root, path)
    if not created:
        return NEXT
    log.action(
        f"{ctx.entry.id} created {len(created)} tests/ file(s) — a normal "
        f"fix may only touch src/; stopping this round and leaving them for "
        f"triage (not deleted): {created[:10]}", action=Action.FAIL)
    # If the agent's own test.py run flipped the entry to done, undo it:
    # leaving it done would orphan the variant (nobody collects or commits
    # it) and skip the src/ work still sitting uncommitted.
    try:
        entries = todo_v2.parse(ctx.todo_path)
    except todo_v2.TodoFormatError:
        return EXIT
    cur = next((e for e in entries if e.id == ctx.entry.id), None)
    if cur is not None and cur.status == 'done':
        todo_v2.mark_reopen(ctx.todo_path, ctx.entry.id)
        log.action(f"{ctx.entry.id} reopened — it was {cur.status} before "
                   f"the new test file was triaged", action=Action.WARN)
    return EXIT


@register
def check_git_guard(ctx) -> str:
    # This attempt's new tests/ files are already rejected by check_new_tests,
    # which runs right after the agent (before check_report_contract's
    # need_help commit and repair dispatch).  Reaching here means the attempt
    # created none; the guard below handles the src/ side.
    # A need_help path that PRESERVED a verified src/ fix already committed
    # it (and the repair committed the test infra) before reaching here —
    # git_guard_check would misread the clean workspace as "no src/ changes
    # found" and abort a fix that is actually complete.  Skip the guard for
    # that flow; verify/commit decide the outcome instead.
    if getattr(ctx, 'need_help_src_fixed', False):
        return NEXT
    # A verify-only report (fixed + empty files_changed) is BY DESIGN a
    # no-change run — git_guard_check's "no src/ changes found" would
    # reject it.  The agent changed nothing; there is nothing to guard.
    # verify_regression below judges whether the test really passes.
    if getattr(ctx, 'verify_only', False):
        return NEXT
    pre_tests = set(getattr(ctx, 'preexisting_dirty_tests', ()) or ())
    errs = git_guard_check(
        ctx.root, ctx.entry, ctx.head_before, preexisting_dirty_tests=pre_tests,
    )
    if errs:
        for e in errs:
            log.action(f"{e}", action=Action.FAIL)
        gs = git_status_all(ctx.root)
        # Restore only MODIFIED/DELETED tests (weakening) introduced by THIS attempt.
        # Pre-existing edits and untracked test files are preserved.
        tests_weakened = [
            p for p in (gs['by_type']['modified']['tests']['all']
                        + gs['by_type']['deleted']['tests']['all'])
            if p not in pre_tests
        ]
        if tests_weakened:
            log.action("restoring modified/deleted tests/ ...", action=Action.WARN)
            from git_utils import git_checkout
            git_checkout(ctx.root, list(tests_weakened))
        # Hard guard failures can never self-heal by retrying: the fixer
        # produced NO src/ change (nothing left to commit) or COMMITTED its
        # own change (nothing left dirty), so re-running the same fixer on
        # the same case just repeats the no-op and the entry loops forever
        # (observed: a committed fix was reopened and every retry failed
        # with "no src/ changes found").  Never add a skip (user rule):
        # if the fixer's own test.py run already moved the entry to done
        # via incremental sync (all 4 configs PASS), finish normally;
        # otherwise roll back uncommitted src/ edits and stop this loop
        # run, leaving the entry OPEN for a future invocation to retry
        # (same semantics as the max_iterations fuse).
        hard = [e for e in errs if e.startswith('no src/ changes found')
                or e.startswith('agent made a git commit')]
        if hard:
            try:
                entries = todo_v2.parse(ctx.todo_path)
            except todo_v2.TodoFormatError:
                return ABORT   # corrupt table — stop, do not act blindly
            cur = next((e for e in entries if e.id == ctx.entry.id), None)
            if cur is not None and cur.status == 'done':
                log.action(f"{ctx.entry.id} already done via incremental "
                           f"sync — no src/ change required, finishing",
                           action=Action.OK)
                return NEXT
            dirty = (gs['by_type']['modified']['src']['all']
                     + gs['by_type']['deleted']['src']['all'])
            if dirty:
                # Only THIS attempt's declared files may be discarded.  A
                # dirty file the attempt never declared is another stem's
                # uncommitted fix — measured: discarding those destroyed a
                # verified 016 fix whose commit the layer hook had refused.
                declared = (ctx.report or {}).get('files_changed') or []
                rollback, foreign = src_rollback_plan(dirty, declared)
                if foreign:
                    log.action(
                        f"refusing to roll back {len(foreign)} src/ file(s) "
                        f"this attempt did not declare — they are another "
                        f"stem's uncommitted work: {foreign[:10]}",
                        action=Action.ERROR)
                    if rollback:
                        from git_utils import git_checkout
                        log.action(f"rolling back only this attempt's own "
                                   f"edits: {rollback[:10]}",
                                   action=Action.ERROR)
                        git_checkout(ctx.root, list(rollback))
                    return ABORT
                from git_utils import git_checkout
                log.action(f"rolling back this attempt's uncommitted src/ "
                           f"edits: {rollback[:10]}", action=Action.ERROR)
                git_checkout(ctx.root, list(rollback))
            log.action(
                f"{ctx.entry.id} left open (no src/ change, retrying "
                f"cannot self-heal) — stopping this run; a future "
                f"invocation retries it",
                action=Action.WARN)
            return EXIT
        return _retry_reopen(ctx)   # guard failure — entry stays open, retry
    return NEXT


@register
def unit_pytest(ctx) -> str:
    # Dispatch by `test` (the real unit test file name), not `id` — in the
    # error-to-test flow et_commit may suffix the id on a todo collision
    # (gap_xxx_2) while `test` stays the real name; dispatching by id would
    # run pytest on a nonexistent tests/unit/<id>.py and never pass (same
    # class of bug as verify_regression, fixed for e2e).
    test_file = ctx.root / 'tests' / 'unit' / f'{ctx.entry.test or ctx.entry.id}.py'
    passes = verify.verify_unit_test_passes(test_file)
    if not passes:
        return _retry_reopen(ctx)
    log.action(f"unit test {ctx.entry.id} now PASSES", action=Action.OK)
    return NEXT


@register
def verify_regression(ctx) -> str:
    ok = verify.verify_regression(ctx.entry,
                                  jobs=getattr(ctx.args, 'jobs', 16))
    return NEXT if ok else _retry_reopen(ctx)


@register
def verify_full_regression(ctx) -> str:
    """Run the full suite; the todo table reconciliation decides the verdict.

    ``run_full_regression`` runs every test and syncs the todo table (PASS on
    all configs → done, any failing config → stays open).  No judgement is
    made here — the entry's post-sync status in the table is the truth;
    the next run simply re-reads it."""
    verify.run_full_regression(jobs=getattr(ctx.args, 'jobs', 16),
                               todo_path=ctx.todo_path)
    return NEXT


@register
def commit_src(ctx) -> str:
    """Commit the src/ fix.  Independent of the entry's todo status: a
    failed or skipped commit must never roll the entry back to open (the
    external harness may own the commit), so this only warns and
    continues."""
    me = git_config_user_name(ctx.root)
    agent_name = agent_mod.agent_name(getattr(ctx.args, 'agent', None), role='tdd')
    committed = _commit_src(ctx.root, ctx.entry, f"{me}/{agent_name}",
                            files_changed=ctx.report.get('files_changed')
                            if ctx.report else None)
    if committed:
        # 契约 JSON 已消费完毕,用后即删(durable record = 完整输出 log)
        report_mod.remove_report(ctx.root, ctx.entry.id)
    else:
        # Non-fatal BY CONTRACT: the external harness may own the commit, so
        # a failed or skipped commit must never roll the entry back or stop
        # the flow (see this function's docstring and
        # tests/test_tdd_flow.py::test_commit_failure_keeps_done).
        #
        # The work is not lost to that: the give-up rollback refuses to
        # discard a file the current attempt did not declare, so an
        # uncommitted fix survives until a human (or the harness) commits
        # it.  That guard, not a fatal commit, is what protects it —
        # measured: a verified 016 fix whose commit the layer hook refused
        # used to be destroyed by the next stem's rollback.
        log.action("commit skipped/failed — src/ left uncommitted (the next "
                   "attempt's rollback will refuse to discard it)",
                   action=Action.WARN)
    return NEXT


# ── flow factory ──────────────────────────────────────────────
def tdd_flow(args) -> list:
    """TDD flow: fix every open todo_v2 entry, looping until none remain.

    The loop's ONLY end condition is the todo table having no open entries
    (``has_open_entry`` re-reads the table each iteration — no state
    snapshot).  Each iteration takes the FIRST open entry, runs one agent
    fix + full regression (which syncs the table: PASS → done, fail →
    stays open), commits, then loops back and re-reads.  A fixed entry
    leaves the open list; a failed one stays open and is retried until it
    passes — nothing is ever skipped for exhausting attempts.
    ``max_iterations`` is only a dead-loop fuse against the table never
    shrinking (default 100), not a per-entry attempt limit.
    """
    return [
        'todo_parse',
        {'loop': 'entry_loop',
         'cond': has_open_entry,
         'max_iter': args.max_iterations,
         'body': [
             'todo_next_entry',
             'agent_tdd_task',
             'check_new_tests',
             'check_report_contract',
             'check_git_guard',
             {'branch': 'verify_kind',
              'selector': entry_kind,
              'cases': {'unit': ['unit_pytest'],
                        'default': ['verify_regression']}},
              'verify_full_regression',
              'commit_src',
          ]},
    ]
