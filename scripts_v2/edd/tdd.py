"""TDD loop v2 — deterministic fix workflow.

The agent is treated as a constrained worker: a fixed task book, a fixed
output contract (report.json), and script-side post-checks.  All git
operations and todo_v2.yml mutations are done by the script, never by the
agent.
"""


import json
from pathlib import Path

from git_utils import git_config_user_name, git_head, git_commit

from . import report as report_mod
from . import todo_v2
from .config import PROJECT_ROOT, root_config_path
from .gitguard import git_status_all
from alcorpora.verify import log
from alcorpora.verify.log import Action


# ── Task book template (fixed; the agent follows it step by step) ──
def _load_prompt(key: str, root: Path) -> list[str]:
    """Load a prompt template from config.json (user-owned)."""
    cfg = json.loads(root_config_path(root).read_text(encoding='utf-8'))
    lines = cfg['prompt'][key]
    return lines if isinstance(lines, list) else [lines]


def build_task(entry: todo_v2.Entry, root: Path) -> str:
    """Assemble the TDD task: the user-owned prompt.tdd template from
    config.json (contract included in the template), filled in."""
    first_todo = f"{entry.id} [{entry.fail_type}: {', '.join(entry.configs)}]" \
        if entry.configs else entry.id
    return '\n'.join(_load_prompt('tdd', root)).format(
        first_todo=first_todo,
        entry_id=entry.id)



# ── Post-checks ───────────────────────────────────────────────
def git_guard_check(root: Path, entry: todo_v2.Entry,
                    head_before: str) -> list[str]:
    """Script-side git guard: no commit, tests/ not weakened, src/ changed.

    Returns error list (empty = ok).

    ``tests/`` policy: MODIFYING or DELETING an existing test is forbidden
    (weakening).  ADDING a new (untracked) test file is ALLOWED — that is
    the fixer's discriminating variant (a new test that a proxy fix would
    fail on, committed separately via commit-gap).
    """
    errs: list[str] = []
    if git_head(root) != head_before:
        errs.append('agent made a git commit — forbidden')
    gs = git_status_all(root)
    t = gs['by_type']
    tests_weakened = (t['modified']['tests']['all'] + t['deleted']['tests']['all'])
    if tests_weakened:
        errs.append(f'tests/ was modified/deleted: {tests_weakened[:10]}')
    src_dirty = t['modified']['src']['all'] + t['untracked']['src']['all']
    if not src_dirty:
        errs.append('no src/ changes found')
    return errs


def commit_src(root: Path, entry: todo_v2.Entry, author: str,
               files_changed: list[str] | None = None) -> bool:
    """Commit the src/ changes for this entry.

    When *files_changed* (from the report contract) is given, only those
    files are committed — anything else dirty in src/ is left alone (the
    agent declared exactly what it changed; undeclared changes are not
    smuggled into the fix commit).
    """
    gs = git_status_all(root)
    src_dirty = (gs['by_type']['modified']['src']['all']
                 + gs['by_type']['untracked']['src']['all'])
    if not src_dirty:
        return False
    if files_changed:
        files_changed = [f for f in files_changed if f in src_dirty]
        undeclared = [f for f in src_dirty if f not in files_changed]
        if undeclared:
            log.action(f"src/ changes not declared "
                       f"in report (left uncommitted): {undeclared[:10]}",
                       action=Action.WARN)
        if not files_changed:
            return False
        src_dirty = files_changed
    msg = f"fix: {entry.id} — {entry.fail_type}"
    rc, out = git_commit(root, src_dirty, msg, author=author)
    if rc == 0:
        log.action(f"git commit fix: {msg} "
                   f"({len(src_dirty)} file(s))", action=Action.COMMIT)
        return True
    # Loud on purpose.  A commit here is a real `git commit`, so it runs the
    # repo's pre-commit gate; the agent that wrote this src/ never saw that
    # gate (nothing in its task book mentions it), so a rejection is a real
    # defect it can fix — but only if somebody sees it.  Measured on
    # 016-json-fortran (2026-10-08): the fix was TRUNCATED to the last 200
    # characters and printed at COMMIT level, so three verified fixes sat
    # uncommitted for hours and were eventually destroyed by a later
    # attempt's rollback; one of them had to be redone from scratch.  The
    # full output is what names the gate and the offending line.
    log.action(f"git commit src/ FAILED for {entry.id} "
               f"({len(src_dirty)} file(s)) — src/ left UNCOMMITTED:",
               action=Action.ERROR)
    for line in (out or '').splitlines():
        log.raw(f"      {line}")
    return False




# ── Manual backfill commit (tdd_loop --commit) ────────────────
def commit_entry(args) -> int:
    """Human backfill path: the agent finished a fix but the script-side flow
    never ran (e.g. agent process died after writing no report).  Validates
    the report contract + entry status, then commits src/ only.

    Returns 0 on success, 2 on contract/state violations, 1 on commit failure.
    """
    root = PROJECT_ROOT
    entry_id = args.commit
    try:
        entries = todo_v2.parse(root / 'todo_v2.yml')
    except todo_v2.TodoFormatError as e:
        log.action(f"todo_v2.yml format: {e}", action=Action.ERROR)
        return 2
    entry = next((e for e in entries if e.id == entry_id), None)
    if entry is None:
        log.action(f"{entry_id}", action=Action.ERROR)
        return 2
    if entry.status != 'done':
        log.action(f"条目状态 {entry.status},须为 done 才能提交: {entry_id}",
                   indent=0, action=Action.ERROR)
        return 2
    rpath = report_mod.report_path(root, entry_id)
    rep, errs = report_mod.validate_report_file(rpath, entry_id)
    if errs:
        for e in errs:
            log.action(f"VERIFY FAIL: {e}", indent=0, action=Action.FAIL)
        return 2
    me = git_config_user_name(root)
    if not commit_src(root, entry, f"{me}/human-backfill",
                      files_changed=rep.get('files_changed')):
        log.action("没有可提交的 src/ 改动", indent=0, action=Action.ERROR)
        return 1
    # 契约 JSON 已消费完毕,用后即删(durable record = 完整输出 log)
    report_mod.remove_report(root, entry_id)
    log.action(f"{entry_id} committed (human backfill)", indent=0,
               action=Action.OK)
    return 0
