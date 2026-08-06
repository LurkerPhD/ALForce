"""TDD loop v2 — deterministic fix workflow.

The agent is treated as a constrained worker: a fixed task book, a fixed
output contract (report.json), and script-side post-checks.  All git
operations and todo_v2.md mutations are done by the script, never by the
agent.
"""
from __future__ import annotations

import sys
from pathlib import Path

from git_utils import git_config_user_name, git_head, git_commit

from . import agent as agent_mod
from . import report as report_mod
from . import todo_v2
from . import verify
from .config import PROJECT_ROOT
from .gitguard import git_status_all, verify as gverify
from .log import C, ts

# ── Task book template (fixed; the agent follows it step by step) ──
TASK_TEMPLATE = """你是 deepf2c 的修复执行器。严格按以下固定步骤执行,不得做任何额外操作。

## 任务条目
- 条目 ID: {entry_id}
- 类型: {kind}          # test_case | unit_test | requirement
- 失败类型: {fail_type}
- 失败配置: {configs}
- 测试名: {test}        # 空 = 无自动测试
- 源码 stem: {stem}     # 空 = 未知
- 失败日志: {log_path}  # 空 = 无

## 固定步骤(顺序执行,不可跳过、不可增删)
① 读取上下文:todo_v2.md 中该条目、失败日志(若有)、源码(stem 对应文件或 tests/ 下测试)、cpp_candidates/ 中生成的对应 .cpp
② 只修改 src/(含 src/runtime/)下的文件,修复根因
③ 局部验证:只允许运行单个或子集测试验证
   - test_case 类: scripts_v2/run.py run {test} [--fc <fc>] [-i 4|8](按失败配置)
   - unit_test 类: pytest tests/unit/ 下对应测试文件
④ 把修复结果写入报告文件 {report_path}(JSON,契约见下)
⑤ 停止。禁止:git 操作(add/commit/push/checkout)、修改 tests/ 或 todo_v2.md 或 config.json、
   运行全量回归、修改本任务书之外的文件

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
    return TASK_TEMPLATE.format(
        entry_id=entry.id,
        kind=entry.kind,
        fail_type=entry.fail_type,
        configs=', '.join(entry.configs) or '全部',
        test=entry.test or '',
        stem=entry.stem or '',
        log_path=entry.log_path or '',
        report_path=report_mod.report_path(root, entry.id),
    )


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
            print(f"    [{C['yellow']}WARN{C['reset']}] src/ changes not declared "
                  f"in report (left uncommitted): {undeclared[:10]}")
        if not files_changed:
            return False
        src_dirty = files_changed
    msg = f"fix: {entry.id} — {entry.fail_type}"
    rc, out = git_commit(root, src_dirty, msg, author=author)
    if rc == 0:
        print(f"    [{C['green']}OK{C['reset']}] Committed fix: {msg} "
              f"({len(src_dirty)} file(s))")
        return True
    print(f"    [{C['yellow']}WARN{C['reset']}] git commit src/: {out[-200:]}")
    return False


# ── Per-entry processing ──────────────────────────────────────
def process_entry(entry: todo_v2.Entry, args, root: Path) -> str:
    """One fixed attempt at *entry*. Returns 'done' or 'failed'."""
    me = git_config_user_name(root)
    agent_name = agent_mod.agent_name(args.agent)
    head_before = git_head(root)

    # ①+②+③+④ agent runs the fixed task book
    prompt = build_task(entry, root)
    rc = agent_mod.run(prompt, f'tdd fix {entry.id}',
                       root, agent=args.agent,
                       continue_session=(entry.retries > 0))
    if rc != 0:
        print(f"    [{C['red']}FAIL{C['reset']}] agent exited rc={rc}")
        return 'failed'

    # ② report contract
    rpath = report_mod.report_path(root, entry.id)
    report, errs = report_mod.validate_report_file(rpath, entry.id)
    if errs:
        for e in errs:
            print(f"    [{C['red']}VERIFY FAIL{C['reset']}] {e}")
        return 'failed'
    assert report is not None
    if report['conclusion'] != 'fixed':
        print(f"    [{C['yellow']}WARN{C['reset']}] conclusion={report['conclusion']} — not fixed")
        return 'failed'

    # ③ git guard
    errs = git_guard_check(root, entry, head_before)
    if errs:
        for e in errs:
            print(f"    [{C['red']}VERIFY FAIL{C['reset']}] {e}")
        gs = git_status_all(root)
        tests_dirty = (gs['by_type']['modified']['tests']['all']
                       + gs['by_type']['untracked']['tests']['all'])
        if tests_dirty:
            print(f"    [{C['yellow']}rollback{C['reset']}] restoring tests/ ...")
            from git_utils import git_checkout
            git_checkout(root, ['tests/'])
            from .gap import cleanup_invalid_tests
            cleanup_invalid_tests(set(tests_dirty))
        return 'failed'

    # ④ regression gate (the test on ALL 4 configs)
    if entry.kind in ('unit', 'unit_test'):
        test_file = root / 'tests' / 'unit' / f'{entry.id}.py'
        # verify_unit_test_fails returns True while the test still FAILs;
        # after a real fix it must PASS, so success = not still failing.
        still_fails = verify.verify_unit_test_fails(test_file)
        ok = not still_fails
        if ok:
            print(f"    [{C['green']}VERIFY OK{C['reset']}] unit test {entry.id} now PASSES")
    else:
        ok = verify.verify_regression(entry, jobs=getattr(args, 'jobs', 16))
    if not ok:
        return 'failed'

    # ⑤ full-suite gate: no fix is committed while the whole suite is red
    ok = verify.run_full_regression(jobs=getattr(args, 'jobs', 16))
    if not ok:
        print(f"    [{C['yellow']}WARN{C['reset']}] full regression has failures — "
              f"entry not committed; unrelated failures are reported honestly "
              f"in the next attempt's report")
        return 'failed'

    # ⑥ commit src/ (script-side; agent never commits)
    if not commit_src(root, entry, f"{me}/{agent_name}",
                      files_changed=report.get('files_changed')):
        print(f"    [{C['yellow']}WARN{C['reset']}] no src/ changes to commit")
        return 'failed'
    todo_v2.mark_done(root / 'todo_v2.md', entry.id)
    print(f"    [{C['green']}DONE{C['reset']}] {entry.id} fixed and committed")
    return 'done'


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
        entries = todo_v2.parse(root / 'todo_v2.md')
    except todo_v2.TodoFormatError as e:
        print(f"[{ts()}] {C['red']}ERROR:{C['reset']} todo_v2.md format: {e}")
        return 2
    entry = next((e for e in entries if e.id == entry_id), None)
    if entry is None:
        print(f"[{ts()}] {C['red']}条目不存在:{C['reset']} {entry_id}")
        return 2
    if entry.status != 'done':
        print(f"[{ts()}] {C['red']}条目状态 {entry.status},须为 done 才能提交:{C['reset']} {entry_id}")
        return 2
    rpath = report_mod.report_path(root, entry_id)
    rep, errs = report_mod.validate_report_file(rpath, entry_id)
    if errs:
        for e in errs:
            print(f"[{ts()}] {C['red']}VERIFY FAIL:{C['reset']} {e}")
        return 2
    me = git_config_user_name(root)
    if not commit_src(root, entry, f"{me}/human-backfill",
                      files_changed=rep.get('files_changed')):
        print(f"[{ts()}] {C['red']}没有可提交的 src/ 改动{C['reset']}")
        return 1
    print(f"[{ts()}] {C['green']}OK:{C['reset']} {entry_id} committed (human backfill)")
    return 0


# ── Main loop ─────────────────────────────────────────────────
def run_loop(args) -> int:
    root = PROJECT_ROOT
    todo_path = root / 'todo_v2.md'
    max_iter = args.max_iterations
    only_entry: str | None = getattr(args, 'entry', None)

    for iteration in range(1, max_iter + 1):
        try:
            entries = todo_v2.parse(todo_path)
        except todo_v2.TodoFormatError as e:
            print(f"[{ts()}] {C['red']}ERROR:{C['reset']} todo_v2.md format: {e}")
            return 2
        if only_entry:
            entry = next((e for e in entries if e.id == only_entry), None)
            if entry is None:
                print(f"[{ts()}] {C['red']}条目不存在:{C['reset']} {only_entry}")
                return 2
            if entry.status != 'open':
                print(f"[{ts()}] 条目 {only_entry} 状态 = {entry.status},无需处理")
                return 0
        else:
            entry = todo_v2.next_open(entries)
        if entry is None:
            print(f"[{ts()}] {C['green']}🎉 todo_v2.md 已无 open 条目{C['reset']}")
            return 0
        if entry.kind == 'requirement':
            print(f"[{ts()}] {C['yellow']}条目 {entry.id} 是 requirement,需人工确认后标记 done{C['reset']}")
            return 0

        print(f"\n{'=' * 60}")
        print(f"[{ts()}] TDD iteration {iteration} — {entry.id} "
              f"(attempt {entry.retries + 1})")
        print(f"{'=' * 60}")

        outcome = process_entry(entry, args, root)
        if outcome == 'done':
            if only_entry:
                return 0
            continue
        todo_v2.bump_retries(todo_path, entry.id)
        if entry.retries + 1 >= args.max_entry_attempts:
            todo_v2.mark_skip(todo_path, entry.id)
            print(f"[{ts()}] {C['red']}条目 {entry.id} 连续失败 "
                  f"{args.max_entry_attempts} 次,标记 skip(人工介入){C['reset']}")
        if only_entry:
            return 1

    print(f"[{ts()}] {C['red']}达到全局迭代上限 {max_iter},退出{C['reset']}")
    return 1
