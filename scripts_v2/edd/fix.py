"""Fix flow (edd --fix): extract-gap → verify → commit gap → tdd → reconvert.

Same phase structure as v1, but deterministic: the extract-gap agent follows
a fixed task book and must write a gap report (files under tests/ only);
git commits and todo_v2.md mutations are done by the script, never the agent.
"""


import shutil
import subprocess
import sys
import time
from pathlib import Path

from git_utils import git_commit, snapshot_mtimes

from . import agent as agent_mod
from . import f2c
from . import gap as gap_mod
from . import report as report_mod
from . import todo_v2
from . import verify
from .config import PROJECT_ROOT
from .gitguard import git_status_all, verify as gverify
from . import log
from .log import C

def _load_prompt(key: str, root: Path) -> list[str]:
    """Load a prompt template from config.json (user-owned)."""
    import json
    cfg = json.loads((root / 'config.json').read_text(encoding='utf-8'))
    lines = cfg['prompt'][key]
    return lines if isinstance(lines, list) else [lines]


# Mechanism note appended after the user-owned error_to_gap template:
# the gap report contract is enforced by the flow (verify phase).  If the
# config template ever includes it, remove this note.
GAP_REPORT_NOTE = """

## 报告契约(必须写到 {report_path})
{{
  "schema_version": 1,
  "id": "{report_id}",
  "conclusion": "created | not_created",
  "root_cause": "根因分析(必填)",
  "files_changed": ["tests/...", ...],      # 只能是 tests/ 下的新 gap 文件
  "verification": [
    {{"command": "实际运行的验证命令", "result": "pass | fail", "note": "说明"}}
  ]
}}
"""


def gap_task_prompt(stem: str, subdir: str, fail_summary: str,
                    src_file: str, build_log: str, baseline: bool,
                    report_path: Path, report_id: str) -> str:
    """Assemble the gap-extraction task: the user-owned error_to_gap
    template from config.json, filled in, plus mechanism notes."""
    prompt = '\n'.join(_load_prompt('error_to_gap', PROJECT_ROOT)).format(
        stem=stem, subdir=subdir, fail_summary=fail_summary,
        src_file=src_file, build_log=build_log)
    if baseline:
        prompt += ('\n\n**注意:这是 baseline 失败(整个 PASS 集合的混合构建'
                   '+benchmark),无预设归因 stem,请从日志定位真正出问题的 '
                   'stem。**')
    prompt += GAP_REPORT_NOTE.format(report_path=report_path,
                                     report_id=report_id)
    return prompt


def _gap_report_id(key: str) -> str:
    return f'gap_{Path(key).split("/")[-1]}'


def _find_src_file(cfg: dict, stem: str) -> str:
    for sd in cfg.get('source_dirs', []):
        for ext in ('.f', '.f90', '.F', '.F90'):
            p = Path(sd) / f'{stem}{ext}'
            if p.exists():
                return str(p.resolve())
    return ''


def _add_todo_entry(root: Path, stem: str, fail_type: str, configs: list[str],
                    kind: str = 'e2e_single') -> None:
    """Register the new gap test as an open todo_v2 entry for the tdd phase.

    *kind* is one of the four test kinds (e2e_single/e2e_multi/
    convert_only/unit) — the tdd phase dispatches its verification by it.
    """
    gap_name = f'gap_{stem}'
    entry = todo_v2.Entry(
        id=gap_name,
        status='open',
        kind=kind,
        stem=stem,
        test=gap_name,
        fail_type=fail_type,
        configs=configs,
        created=time.strftime('%Y-%m-%d %H:%M:%S'),
    )
    todo_v2.add_entry(root / 'todo_v2.md', entry)


def _run_tdd(ctx, entry_id: str) -> int:
    """Run the v2 tdd loop focused on one entry. Returns its exit code."""
    loop_cmd = [sys.executable, str(PROJECT_ROOT / 'scripts_v2' / 'tdd_loop.py'),
                '--entry', entry_id]
    if ctx.args.agent:
        loop_cmd += ['--agent', ctx.args.agent]
    try:
        return subprocess.run(loop_cmd, cwd=PROJECT_ROOT, timeout=7200).returncode
    except subprocess.TimeoutExpired:
        log.raw(f"    [{C['red']}TIMEOUT{C['reset']}] tdd_loop.py timed out after 7200s")
        return -1


def _reconvert_if_needed(ctx, src_before: dict) -> None:
    src_after = snapshot_mtimes(PROJECT_ROOT, 'src')
    if src_after == src_before:
        log.info(f"    src/ unchanged — skipping reconvert")
        return
    log.info(f"    src/ modified — reconverting all PASS+WIP stems ...")
    if ctx.cpp_candidates.exists():
        shutil.rmtree(ctx.cpp_candidates)
    f2c.run(ctx, reset=False, force=False, timeout=1800, explicit=False)
    ctx.builder._regenerate_makefiles(ctx.build_curr, ctx.pass_wip_set(),
                                      ctx.fflags, ctx.cxxflags)


def run_fix_for_stem(ctx, key: str, status: str, fail_details: str,
                     log_path: Path, baseline: bool = False) -> str:
    """Run the extract-gap → tdd fix flow for one failing stem.

    Returns 'giveup' (attempts exhausted), 'retry' (extract/verify failed;
    stem left WIP for re-verification), or 'done' (fix flow completed; stem
    left WIP for re-verification).
    """
    tuning = ctx.tuning
    n_attempts = ctx.fix_attempts.get(key, 0)
    if n_attempts >= tuning.max_fix_attempts:
        return 'giveup'
    ctx.fix_attempts[key] = n_attempts + 1
    src_before = snapshot_mtimes(PROJECT_ROOT, 'src')

    stem = Path(key.split('/', 1)[1]).stem
    fail_summary = fail_details if fail_details else status
    src_file = _find_src_file(ctx.cfg, stem) if not baseline else ''
    root = PROJECT_ROOT
    report_id = _gap_report_id(key)
    rpath = report_mod.report_path(root, report_id)

    # ── Phase 1+2: extract + verify (retry loop) ──
    all_valid = False
    new_test_entries: dict = {}
    gap_prefix = 'gap_' if baseline else f'gap_{stem}'
    for verify_attempt in range(tuning.max_verify_retries):
        if verify_attempt > 0:
            log.raw(f"    [{C['cyan']}fix phase 1 retry{C['reset']}] "
                  f"Verify attempt {verify_attempt + 1}/{tuning.max_verify_retries} ...")
        prompt = GAP_TASK_TEMPLATE.format(
            stem=stem, subdir=key.split('/', 1)[0],
            fail_summary=fail_summary[:200], src_file=src_file,
            build_log=log_path,
            baseline_note=('**注意:这是 baseline 失败(整个 PASS 集合的混合构建+benchmark),'
                           '无预设归因 stem,请从日志定位真正出问题的 stem。**'
                           if baseline else ''),
            report_path=rpath, report_id=report_id)
        if verify_attempt > 0:
            prompt = (f"**注意:这是你第{verify_attempt + 1}次尝试,前面的案例已被弃用,"
                      f"请换一种思路重新生成。**\n\n" + prompt)

        rc = agent_mod.run(prompt, f'extract-gap for {key}',
                           root, agent=ctx.args.agent,
                           continue_session=(verify_attempt > 0))
        if rc != 0:
            log.fail(f"Agent returned non-zero")
            _cleanup_untracked_tests()
            break

        # ── Verify A: agent must NOT modify protected paths ──
        if not _verify_a(key, gap_prefix):
            _cleanup_untracked_tests()
            if verify_attempt < tuning.max_verify_retries - 1:
                continue
            break

        # ── Phase 2: classify + structural checks ──
        gs = git_status_all(root)
        changed_tests = set(gs['by_type']['modified']['tests']['all']
                            + gs['by_type']['untracked']['tests']['all']
                            + gs['by_type']['deleted']['tests']['all'])
        new_test_entries = {}
        for t in sorted(changed_tests):
            fmt, tname, cpath = gap_mod.classify_gap_test_path(t, gap_prefix)
            if fmt and tname:
                new_test_entries.setdefault(fmt, {})[tname] = cpath
        if not new_test_entries:
            log.warn(f"No gap test files found under tests/")
            _cleanup_untracked_tests()
            if verify_attempt < tuning.max_verify_retries - 1:
                continue
            break

        all_valid = True
        for fmt in sorted(new_test_entries):
            for tn, cp in sorted(new_test_entries[fmt].items()):
                if fmt == 'e2e_multi':
                    test_dir = root / cp.rstrip('/')
                    missing = [n for n in ('CMakeLists.txt', 'f2c_convert.txt')
                               if not (test_dir / n).exists()]
                    if missing:
                        log.fail(f"{cp} missing: "
                              f"{', '.join(missing)}")
                        all_valid = False
                        break
                if not all_valid:
                    break
            if not all_valid:
                break

        # ── Verify C: test must FAIL on deepf2c; Fortran must run ──
        if all_valid:
            for fmt in sorted(new_test_entries):
                for tn, cp in sorted(new_test_entries[fmt].items()):
                    log.info(f"    Verifying {tn} ({fmt}) ...")
                    if fmt == 'unit':
                        fails = verify.verify_unit_test_fails(root / cp)
                    else:
                        fails = verify.verify_test_fails(tn)
                    if not gverify(fails, f'{fmt} test {tn} does not FAIL — invalid test case',
                                   root):
                        all_valid = False
                        break
                    if fmt in ('e2e_single', 'e2e_multi') \
                            and not gverify(verify.verify_test_passes_fortran(tn),
                                            f'Fortran binary not found for {tn}', root):
                        all_valid = False
                        break
                if not all_valid:
                    break

        if all_valid:
            # ── Commit gap test (script-side; no commit-gap skill) ──
            commit_paths = sorted({cp for m in new_test_entries.values()
                                   for cp in m.values()})
            me = __import__('git_utils', fromlist=['git_config_user_name']).git_config_user_name(root)
            msg = f"gap: {stem} — {fail_summary[:60]}"
            rc, out = git_commit(root, commit_paths, msg, author=f"{me}/{agent_mod.agent_name(ctx.args.agent)}")
            if rc == 0:
                log.ok(f"Committed gap test: {msg}")
            else:
                log.warn(f"git commit gap: {out[-200:]}")
            # Register in todo_v2.md for the tdd phase (kind = gap format)
            first_fmt = sorted(new_test_entries)[0]
            _add_todo_entry(root, stem, status, [], kind=first_fmt)
            break

        # ── Verification failed: discard only invalid untracked files ──
        _cleanup_invalid_gap_files(gap_prefix)
        if verify_attempt < tuning.max_verify_retries - 1:
            log.warn(f"Verification failed — retrying Phase 1+2")
        else:
            log.fail(f"Verification failed after "
                  f"{tuning.max_verify_retries} attempts")
    # ── End of Phase 1+2 ──

    if not all_valid or not new_test_entries:
        _cleanup_invalid_gap_files(gap_prefix)
        ctx.stem_status[key] = 'WIP'
        ctx.save()
        return 'retry'

    # ── Phase 4: tdd fix (focused on the new gap entry) ──
    entry_id = f'gap_{stem}' if not baseline else _gap_report_id(key)
    tdd_rc = _run_tdd(ctx, entry_id)
    if tdd_rc != 0:
        log.fail(f"tdd_loop.py exited {tdd_rc}")
        ctx.stem_status[key] = 'WIP'
        ctx.save()
        return 'retry'

    # ── Verify: tests/ untouched by tdd; entry marked done ──
    gs = git_status_all(root)
    tests_dirty = (gs['by_type']['modified']['tests']['all']
                   + gs['by_type']['untracked']['tests']['all']
                   + gs['by_type']['deleted']['tests']['all'])
    if not gverify(not tests_dirty, f'tdd_loop modified tests/: {tests_dirty[:10]}',
                   root, 'tests'):
        ctx.stem_status[key] = 'WIP'
        ctx.save()
        return 'retry'
    try:
        entries = todo_v2.parse(root / 'todo_v2.md')
        entry = next((e for e in entries if e.id == entry_id), None)
        done = entry is not None and entry.status == 'done'
    except todo_v2.TodoFormatError:
        done = False
    if not gverify(done, f'todo entry {entry_id} not marked done after tdd', root):
        ctx.stem_status[key] = 'WIP'
        ctx.save()
        return 'retry'

    # ── Reconvert after src/ changes (same as v1) ──
    _reconvert_if_needed(ctx, src_before)

    # Stay on this stem for re-verification next cycle
    ctx.stem_status[key] = 'WIP'
    (ctx.build_curr / key.split('/', 1)[0] / f'{stem}.o').unlink(missing_ok=True)
    ctx.save()
    log.ok(f"Stem {key} kept as WIP for re-verification")
    return 'done'


# ── Verify A helpers ──────────────────────────────────────────
def _verify_a(key: str, gap_prefix: str) -> bool:
    root = PROJECT_ROOT
    gs = git_status_all(root)
    t = gs['by_type']
    ok = True
    # tests/: forbid modifying/deleting existing tests (gap_* of THIS stem exempt)
    old_test_mods = [f for f in t['modified']['tests']['all'] + t['deleted']['tests']['all']
                     if not gap_mod.is_gap_test_path(f, gap_prefix)]
    ok &= gverify(not old_test_mods, f'Agent modified existing test files: {old_test_mods}',
                  root, 'tests')
    src_mods = t['modified']['src']['all'] + t['untracked']['src']['all']
    ok &= gverify(not src_mods, f'Agent modified src/: {src_mods}', root, 'src')
    nastran_mods = t['modified']['nastran'] + t['untracked']['nastran']
    ok &= gverify(not nastran_mods,
                  f'Agent modified NASTRAN source: {nastran_mods}',
                  root, 'benchmarks/NASTRAN-95/source')
    bd_mods = t['modified']['build_nastran'] + t['untracked']['build_nastran']
    ok &= gverify(not bd_mods, f'Agent modified build_nastran/: {bd_mods}', root)
    # Any other src/ change (deleted / staged) is equally forbidden — use
    # the pre-categorized git status instead of re-deriving from raw paths.
    src_bad = t['deleted']['src']['all'] + t['staged']['src']['all']
    ok &= gverify(not src_bad, f'Agent changed src/ (deleted/staged): {src_bad}',
                  root, 'src')
    return ok


def _cleanup_untracked_tests() -> None:
    gs = git_status_all(PROJECT_ROOT)
    gap_mod.cleanup_invalid_tests(set(gs['by_type']['untracked']['tests']['all']))


def _cleanup_invalid_gap_files(gap_prefix: str) -> None:
    gs = git_status_all(PROJECT_ROOT)
    files = {f for f in gs['by_type']['untracked']['tests']['all']
             if gap_mod.is_gap_test_path(f, gap_prefix)}
    gap_mod.cleanup_invalid_tests(files)
