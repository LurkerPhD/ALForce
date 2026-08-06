"""TDD flow modules: every step of the deterministic fix loop as an
atomic, registered module.  The flow itself (TDD_FLOW factory) is just an
ordering of these names — reorder/replace to change the flow.
"""


from git_utils import git_config_user_name, git_head

from .. import agent as agent_mod
from .. import report as report_mod
from .. import todo_v2
from .. import verify

from ..gitguard import git_status_all
from .. import log
from ..log import C, ts
from ..mod import NEXT, RETRY, EXIT, ABORT, register
from ..tdd import build_task, commit_src as _commit_src, git_guard_check

# ── conditions / selectors (for Loop / Branch nodes) ──────────
def has_open_entry(ctx) -> bool:
    return todo_v2.next_open(todo_v2.parse(ctx.todo_path)) is not None


def entry_not_done(ctx) -> bool:
    return ctx.entry is not None and ctx.entry.status == 'open'


def entry_kind(ctx) -> str:
    return 'unit' if ctx.entry.kind in ('unit', 'unit_test') else 'default'


# ── modules ───────────────────────────────────────────────────
@register
def todo_parse(ctx) -> str:
    try:
        ctx.entries = todo_v2.parse(ctx.todo_path)
        return NEXT
    except todo_v2.TodoFormatError as e:
        log.error(f"todo_v2.md format: {e}")
        return ABORT


@register
def todo_next_entry(ctx) -> str:
    ctx.entries = todo_v2.parse(ctx.todo_path)  # fresh (statuses change)
    entry = todo_v2.next_open(ctx.entries)
    if entry is None:
        log.ok(f"todo_v2.md 已无 open 条目{C['reset']}")
        return EXIT
    if entry.kind == 'requirement':
        log.warn(f"{entry.id} 是 requirement,"
              f"需人工确认后标记 done{C['reset']}")
        return EXIT
    ctx.entry = entry
    print(f"\n{'=' * 60}\n[{ts()}] TDD — {entry.id} (attempt {entry.retries + 1})\n{'=' * 60}")
    return NEXT


@register
def todo_focus_entry(ctx) -> str:
    """Focus mode: pick the exact entry named by --entry."""
    entries = todo_v2.parse(ctx.todo_path)
    entry = next((e for e in entries if e.id == ctx.args.entry), None)
    if entry is None:
        log.error(f"{ctx.args.entry}")
        return ABORT
    if entry.status != 'open':
        log.info(f"条目 {entry.id} 状态 = {entry.status},无需处理", indent=0)
        return EXIT
    ctx.entry = entry
    print(f"\n{'=' * 60}\n[{ts()}] TDD — {entry.id} (attempt {entry.retries + 1})\n{'=' * 60}")
    return NEXT


@register
def agent_tdd_task(ctx) -> str:
    ctx.head_before = git_head(ctx.root)
    rc = agent_mod.run(build_task(ctx.entry, ctx.root),
                       f'tdd fix {ctx.entry.id}', ctx.root,
                       agent=ctx.args.agent,
                       continue_session=(ctx.entry.retries > 0))
    if rc != 0:
        log.fail(f"agent exited rc={rc}")
        return RETRY
    return NEXT


@register
def check_report_contract(ctx) -> str:
    rpath = report_mod.report_path(ctx.root, ctx.entry.id)
    rep, errs = report_mod.validate_report_file(rpath, ctx.entry.id)
    if errs:
        for e in errs:
            log.fail(f"{e}")
        return RETRY
    if rep['conclusion'] != 'fixed':
        log.warn(f"conclusion={rep['conclusion']} "
              f"— not fixed")
        return RETRY
    ctx.report = rep
    return NEXT


@register
def check_git_guard(ctx) -> str:
    errs = git_guard_check(ctx.root, ctx.entry, ctx.head_before)
    if errs:
        for e in errs:
            log.fail(f"{e}")
        gs = git_status_all(ctx.root)
        tests_dirty = (gs['by_type']['modified']['tests']['all']
                       + gs['by_type']['untracked']['tests']['all'])
        if tests_dirty:
            log.warn(f"restoring tests/ ...")
            from git_utils import git_checkout
            git_checkout(ctx.root, ['tests/'])
            from ..gap import cleanup_invalid_tests
            cleanup_invalid_tests(set(tests_dirty))
        return RETRY
    return NEXT


@register
def unit_pytest(ctx) -> str:
    test_file = ctx.root / 'tests' / 'unit' / f'{ctx.entry.id}.py'
    still_fails = verify.verify_unit_test_fails(test_file)
    if still_fails:
        return RETRY
    log.ok(f"unit test {ctx.entry.id} now PASSES")
    return NEXT


@register
def verify_regression(ctx) -> str:
    ok = verify.verify_regression(ctx.entry,
                                  jobs=getattr(ctx.args, 'jobs', 16))
    return NEXT if ok else RETRY


@register
def verify_full_regression(ctx) -> str:
    ok = verify.run_full_regression(jobs=getattr(ctx.args, 'jobs', 16))
    if not ok:
        log.warn(f"full regression has failures — "
              f"entry not committed; unrelated failures are reported honestly "
              f"in the next attempt's report")
    return NEXT if ok else RETRY


@register
def commit_src(ctx) -> str:
    me = git_config_user_name(ctx.root)
    agent_name = agent_mod.agent_name(ctx.args.agent)
    if not _commit_src(ctx.root, ctx.entry, f"{me}/{agent_name}",
                       files_changed=ctx.report.get('files_changed')
                       if ctx.report else None):
        log.warn(f"no src/ changes to commit")
        return RETRY
    return NEXT


@register
def todo_mark_done(ctx) -> str:
    todo_v2.mark_done(ctx.todo_path, ctx.entry.id)
    ctx.entry.status = 'done'  # keep the in-memory entry in sync
    log.ok(f"{ctx.entry.id} fixed and committed")
    return NEXT


@register
def todo_bump_retries(ctx) -> str:
    if ctx.entry.status == 'open':  # only failed attempts count
        todo_v2.bump_retries(ctx.todo_path, ctx.entry.id)
        ctx.entry.retries += 1
        log.warn(f"{ctx.entry.id} attempt failed "
              f"({ctx.entry.retries}/{ctx.args.max_entry_attempts})")
    return NEXT


@register
def todo_mark_skip_if_exhausted(ctx) -> str:
    if ctx.entry.status == 'open' \
            and ctx.entry.retries >= ctx.args.max_entry_attempts:
        todo_v2.mark_skip(ctx.todo_path, ctx.entry.id)
        ctx.entry.status = 'skip'
        log.fail(f"{ctx.entry.id} 连续失败 "
              f"{ctx.args.max_entry_attempts} 次,标记 skip(人工介入){C['reset']}")
    return NEXT


# ── flow factory ──────────────────────────────────────────────
def tdd_flow(args) -> list:
    """TDD flow: fix every open todo_v2 entry (bounded per-entry attempts).

    Entry loop: for each open entry, attempt the fixed sequence until the
    entry is done or max_entry_attempts is hit (then skipped).  Global
    max_iterations bounds the whole flow.
    """
    return [
        'todo_parse',
        {'loop': 'entry_loop',
         'cond': has_open_entry,
         'max_iter': args.max_iterations,
         'body': [
             'todo_next_entry',
             {'loop': 'attempt_loop',
              'cond': entry_not_done,
              'max_iter': args.max_entry_attempts,
              'body': [
                  # count the attempt FIRST so retried bodies (RETRY
                  # restarts from the top) always accumulate attempts
                  'todo_bump_retries',
                  'agent_tdd_task',
                  'check_report_contract',
                  'check_git_guard',
                  {'branch': 'verify_kind',
                   'selector': entry_kind,
                   'cases': {'unit': ['unit_pytest'],
                             'default': ['verify_regression']}},
                  'verify_full_regression',
                  'commit_src',
                  'todo_mark_done',
              ]},
             'todo_mark_skip_if_exhausted',
         ]},
    ]
