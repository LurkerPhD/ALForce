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
from .config import PROJECT_ROOT
from .gitguard import git_status_all
from . import log


# ── Task book template (fixed; the agent follows it step by step) ──
def _load_prompt(key: str, root: Path) -> list[str]:
    """Load a prompt template from config.json (user-owned)."""
    cfg = json.loads((root / 'config.json').read_text(encoding='utf-8'))
    lines = cfg['prompt'][key]
    return lines if isinstance(lines, list) else [lines]


# Mechanism note appended after the user-owned template: the report
# contract is enforced by the flow (check_report_contract).  If the
# config template ever includes it, remove this note.
_REPORT_NOTE = """

## 报告契约(必须写到 {report_path})
{{
  "schema_version": 1,
  "id": "{entry_id}",
  "conclusion": "fixed | not_fixed | need_help",
  "root_cause": "根因分析(必填)",
  "files_changed": ["src/...", ...],
  "verification": [
    {{"command": "实际运行的验证命令", "result": "pass | fail", "note": "说明"}}
  ]
}}

## 完成标准
conclusion=fixed 且 files_changed 全部在 src/ 下,verification 如实记录。
外部脚本会做最终回归验证与提交,你不需要也不允许做 git 操作。
"""


def build_task(entry: todo_v2.Entry, root: Path) -> str:
    """Assemble the TDD task: the user-owned prompt.tdd template from
    config.json, filled in, plus the mechanism note (report contract)."""
    first_todo = f"{entry.id} [{entry.fail_type}: {', '.join(entry.configs)}]" \
        if entry.configs else entry.id
    task = '\n'.join(_load_prompt('tdd', root)).format(
        first_todo=first_todo)
    task += _REPORT_NOTE.format(
        report_path=report_mod.report_path(root, entry.id),
        entry_id=entry.id)
    return task



# ── Post-checks ───────────────────────────────────────────────
def git_guard_check(root: Path, entry: todo_v2.Entry,
                    head_before: str) -> list[str]:
    """Script-side git guard: no commit, tests/ untouched, src/ changed.

    Returns error list (empty = ok).
    """
    errs: list[str] = []
    if git_head(root) != head_before:
        errs.append('agent made a git commit — forbidden')
    gs = git_status_all(root)
    t = gs['by_type']
    tests_dirty = (t['modified']['tests']['all'] + t['untracked']['tests']['all']
                   + t['deleted']['tests']['all'])
    if tests_dirty:
        errs.append(f'tests/ was modified: {tests_dirty[:10]}')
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
            log.warn(f"src/ changes not declared "
                  f"in report (left uncommitted): {undeclared[:10]}")
        if not files_changed:
            return False
        src_dirty = files_changed
    msg = f"fix: {entry.id} — {entry.fail_type}"
    rc, out = git_commit(root, src_dirty, msg, author=author)
    if rc == 0:
        log.ok(f"Committed fix: {msg} "
              f"({len(src_dirty)} file(s))")
        return True
    log.warn(f"git commit src/: {out[-200:]}")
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
        log.error(f"todo_v2.yml format: {e}")
        return 2
    entry = next((e for e in entries if e.id == entry_id), None)
    if entry is None:
        log.error(f"{entry_id}")
        return 2
    if entry.status != 'done':
        log.error(f"条目状态 {entry.status},须为 done 才能提交: {entry_id}", indent=0)
        return 2
    rpath = report_mod.report_path(root, entry_id)
    rep, errs = report_mod.validate_report_file(rpath, entry_id)
    if errs:
        for e in errs:
            log.fail(f"VERIFY FAIL: {e}", indent=0)
        return 2
    me = git_config_user_name(root)
    if not commit_src(root, entry, f"{me}/human-backfill",
                      files_changed=rep.get('files_changed')):
        log.error(f"没有可提交的 src/ 改动", indent=0)
        return 1
    log.ok(f"{entry_id} committed (human backfill)", indent=0)
    return 0


