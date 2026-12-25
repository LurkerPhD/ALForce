"""TDD loop v2 — deterministic fix workflow.

The agent is treated as a constrained worker: a fixed task book, a fixed
output contract (report.json), and script-side post-checks.  All git
operations and todo table updates are done by the script, never by the
agent.
"""


import hashlib
import subprocess
from pathlib import Path

from git_utils import (
    git_config_user_name,
    git_diff_names,
    git_head,
    git_commit,
    git_restore_staged_deletes_present_on_disk,
)

from . import report as report_mod
from . import store, todo_v2
from .config import PROJECT_ROOT, load_root_config
from .gitguard import git_status_all
from alcorpora.verify import log
from alcorpora.verify.log import Action


# ── Task book template (fixed; the agent follows it step by step) ──
def _load_prompt(key: str, root: Path) -> list[str]:
    """Load a prompt template from merged default_config.json + config.json."""
    cfg = load_root_config(root)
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
                    head_before: str,
                    preexisting_dirty_tests: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """Script-side git guard: no commit, tests/ not weakened, src/ changed.

    Returns error list (empty = ok).

    ``tests/`` policy: the normal fixer may only change ``src/``.
    MODIFYING or DELETING an existing test is rejected here (weakening);
    ADDING a new test file is rejected by the flow's new-test guard
    (:func:`tests_snapshot` / :func:`new_test_files`), which stops the
    round and preserves the file for triage.  Neither kind of test change
    is ever committed by the TDD flow.
    """
    errs: list[str] = []
    if git_head(root) != head_before:
        errs.append('agent made a git commit — forbidden')
    restored = git_restore_staged_deletes_present_on_disk(root)
    if restored:
        log.action(
            f'.git/index had {len(restored)} staged deletion(s) whose files still exist on disk '
            f'— restored index entries from HEAD (worktree preserved): {restored[:5]}',
            action=Action.WARN,
        )
    gs = git_status_all(root)
    t = gs['by_type']
    pre_tests = set(preexisting_dirty_tests or ())
    staged_tests_del = git_diff_names(root, ['tests'], staged=True, filters='D')
    tests_weakened = [
        p for p in dict.fromkeys(
            t['modified']['tests']['all']
            + t['deleted']['tests']['all']
            + staged_tests_del
        )
        if p not in pre_tests
    ]
    if tests_weakened:
        errs.append(f'tests/ was modified/deleted: {tests_weakened[:10]}')
    src_dirty = t['modified']['src']['all'] + t['untracked']['src']['all']
    if not src_dirty:
        errs.append('no src/ changes found')
    return errs


# ── tests/ new-file guard ─────────────────────────────────────
def tests_snapshot(root: Path) -> dict[str, str]:
    """Digest every tracked file under ``tests/`` plus every untracked and
    staged file there, as of now.

    The normal TDD fixer may only change ``src/``.  To tell THIS attempt's
    new test files from files that were already there (another stem's
    untracked work, a human's WIP), the flow records this snapshot before
    the agent runs and diffs against it afterwards — a path absent before
    and present now is this attempt's product.  Tracked-file digests are
    recorded too, so an agent that stages a tracked test cannot slip past
    by making it look "already there".

    A missing/odd path never raises: an unreadable file simply has no
    digest, and the path still counts as present (its existence is what
    the guard compares).
    """
    from git_utils import git_status
    result: dict[str, str] = {}
    tracked = subprocess.run(
        ['git', '-C', str(root), 'ls-files', '-z', '--', 'tests'],
        capture_output=True, text=True).stdout
    for name in tracked.split('\0'):
        if name:
            result[name] = _digest(root / name)
    st = git_status(root, ['tests'])
    for name in st['untracked'] + st['staged'] + st.get('index_added', []):
        if name.startswith('tests/'):
            result[name] = _digest(root / name)
    return result


def _digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except (OSError, ValueError):
        return ''


def new_test_files(root: Path, before: dict[str, str]) -> list[str]:
    """test files created (untracked or index-added) by this attempt.

    ``before`` is the pre-attempt :func:`tests_snapshot`.  A path under
    ``tests/`` that is untracked or index-added NOW but was neither tracked
    nor untracked/staged/index-added before is new to this attempt.

    Index-added (porcelain ``A``/``R``/``C`` in the X column, which includes
    ``AM``: added then edited) is read from the index precisely so a worktree
    modification cannot hide it.  Modified *tracked* tests are the git
    guard's domain, not this one — they already existed, so they are not
    "new".
    """
    from git_utils import git_status
    st = git_status(root, ['tests'])
    present = set(st['untracked']) | set(st['staged']) | set(
        st.get('index_added', []))
    return sorted(p for p in present
                  if p.startswith('tests/') and p not in before)


def commit_src_with_output(root: Path, entry: todo_v2.Entry, author: str,
                           files_changed: list[str] | None = None,
                           unit_key: str | None = None) -> tuple[bool, str]:
    """Commit ``src/`` changes for this entry and return ``(committed, err_out)``.

    When *files_changed* (from the report contract) is given, only those
    files are committed — anything else dirty in src/ is left alone (the
    agent declared exactly what it changed; undeclared changes are not
    smuggled into the fix commit).  When *unit_key* is given, appends an
    ``ALForce-Unit: <unit_key>`` trailer to the commit message.
    """
    restored = git_restore_staged_deletes_present_on_disk(root)
    if restored:
        log.action(
            f'.git/index had {len(restored)} staged deletion(s) whose files still exist on disk '
            f'— restored index entries from HEAD (worktree preserved): {restored[:5]}',
            action=Action.WARN,
        )
    gs = git_status_all(root)
    src_dirty = (gs['by_type']['modified']['src']['all']
                 + gs['by_type']['untracked']['src']['all'])
    if not src_dirty:
        return False, 'no dirty src/ files to commit'
    if files_changed:
        files_changed = [f for f in files_changed if f in src_dirty]
        undeclared = [f for f in src_dirty if f not in files_changed]
        if undeclared:
            return (
                False,
                'undeclared dirty src/ files present (verified tree differs from '
                f'declared commit set): {undeclared[:10]}',
            )
        if not files_changed:
            return (
                False,
                'no declared src/ files dirty to commit',
            )
        src_dirty = files_changed
    msg = f"fix: {entry.id} — {entry.fail_type}"
    if unit_key:
        msg = f"{msg}\n\nALForce-Unit: {unit_key.strip()}\n"
    rc, out = git_commit(root, src_dirty, msg, author=author)
    if rc == 0:
        log.action(f"git commit fix: {msg} "
                   f"({len(src_dirty)} file(s))", action=Action.COMMIT)
        return True, ''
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
    return False, (out or f'git commit exited rc={rc}').strip()


def commit_src(root: Path, entry: todo_v2.Entry, author: str,
               files_changed: list[str] | None = None,
               unit_key: str | None = None) -> bool:
    """Commit the src/ changes for this entry."""
    committed, _ = commit_src_with_output(
        root, entry, author, files_changed=files_changed, unit_key=unit_key,
    )
    return committed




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
        entries = todo_v2.parse(store.db_path_for_repo(root))
    except todo_v2.TodoFormatError as e:
        log.action(f"Invalid todo entry: {e}", action=Action.ERROR)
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
