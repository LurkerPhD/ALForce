"""Fine-grained 7-unit Temporal activities for ``TddWorkflow`` (Plan §2.2A).

Resolves conflicts C1 and C4 from ``docs/ignore/ctx-migration-table.md``:
- ``u_tdd_select_entry``: selects next dispatchable open todo entry (or checks
  ``focus_entry_id``) via ``Store``, records ``head_before``.
- ``u_tdd_agent_fix``: runs ``agent_tdd_task`` + ``check_new_tests`` + report
  contract parsing with NO hidden git commit and NO second agent call on
  ``need_help``; emits ``EventSink`` events and bridges ``on_heartbeat`` to
  ``activity.heartbeat``.
- ``u_tdd_repair_test``: conditional unit invoked only on ``need_help``; if
  ``need_help_src_fixed`` is True, commits ``src/`` with ``ALForce-Unit``
  trailer first, then runs the ``repair-test-case`` agent.
- ``u_tdd_git_guard``: runs ``tdd_mods.check_git_guard`` with explicit
  ``head_before``, ``verify_only``, ``need_help_src_fixed``, and ``report``.
- ``u_tdd_targeted_verify``: runs ``unit_pytest`` or single-case
  ``verify_regression`` (fast fail before full regression).
- ``u_tdd_full_regression``: runs ``verify.run_full_regression`` (all 4
  configs), keyed by ``(entry_id, src_worktree_hash, tests_worktree_hash)``.
- ``u_tdd_commit_src``: commits ``src/`` with ``ALForce-Unit: <unit_key>``
  trailer, then marks ``todo=done`` and ``units=completed`` in a SINGLE
  ``Store.tx()``, and deletes the report file.
"""

from __future__ import annotations

import inspect
import json
import subprocess
from dataclasses import asdict
from pathlib import Path
from typing import Any

from temporalio import activity

from alcorpora.verify import log
from alcorpora.verify.log import Action
from git_utils import git, git_checkout, git_config_user_name, git_head

from edd import agent as agent_mod
from edd import config as edd_config
from edd import events
from edd import report as report_mod
from edd import store as store_mod
from edd import tdd as tdd_mod
from edd import todo_v2
from edd import verify
from edd.gitguard import git_status_all
from edd.mod import ABORT, EXIT, NEXT, RETRY
from edd.modules import tdd_mods

from .ctx_shim import CtxShim, WorkflowConfig
from .signals import UnitStatus
from .tdd_types import (
    ACT_TDD_AGENT_FIX,
    ACT_TDD_CODE_REVIEW,
    ACT_TDD_COMMIT_SRC,
    ACT_TDD_FULL_REGRESSION,
    ACT_TDD_GIT_GUARD,
    ACT_TDD_REPAIR_TEST,
    ACT_TDD_SELECT_ENTRY,
    ACT_TDD_TARGETED_VERIFY,
    TddCodeReviewInput,
    TddCodeReviewResult,
    TddCommitInput,
    TddCommitResult,
    TddFixInput,
    TddFixResult,
    TddFullRegInput,
    TddGitGuardInput,
    TddGitGuardResult,
    TddRepairInput,
    TddRepairResult,
    TddSelectInput,
    TddSelectResult,
    TddTargetedVerifyInput,
    TddVerifyResult,
)
from .unit import (
    UnitHandle,
    UnitResult,
    _activity_meta,
    run_unit,
    worktree_hash,
)


# ── Helpers ──────────────────────────────────────────────────────────────

def _resolve_paths(
    repo_root: str,
    db_path: str = '',
) -> tuple[Path, Path]:
    root = Path(repo_root).resolve() if repo_root else edd_config.PROJECT_ROOT
    dpath = Path(db_path).resolve() if db_path else store_mod.db_path_for_repo(root)
    return root, dpath


def _safe_git_head(root: Path) -> str:
    if not (root / '.git').exists():
        return ''
    try:
        return git_head(root)
    except Exception:
        return ''


def _verify_env_hash(root: Path) -> str:
    """Fingerprint verification inputs outside ``src/`` and ``tests/``.

    Covers flow scripts/CMake, runner/verify drivers, default config,
    ``ALCorpora`` submodule gitlink, and installed compiler version lines so
    changing any of them invalidates cached PASS verification results (H5).
    """
    import hashlib
    import shutil
    import subprocess

    h = hashlib.sha256()
    if (root / '.git').exists():
        h.update(b'flow\0')
        h.update(worktree_hash(root, 'scripts_v2/flow').encode('utf-8'))
        h.update(b'\0')
        sub_proc = subprocess.run(
            ['git', '-C', str(root), 'rev-parse', '--verify', '-q', 'HEAD:ALCorpora'],
            capture_output=True, text=True, check=False,
        )
        h.update(b'alcorpora\0')
        h.update((sub_proc.stdout.strip() if sub_proc.returncode == 0 else '').encode('utf-8'))
        h.update(b'\0')
    for rel in (
        'scripts_v2/test.py',
        'scripts_v2/edd/verify.py',
        'scripts_v2/edd/runner.py',
        'configs/default_config.json',
    ):
        p = root / rel
        h.update(rel.encode('utf-8') + b'\0')
        if p.is_file():
            h.update(p.read_bytes())
        h.update(b'\0')
    for tool in ('g++', 'gfortran', 'ifort'):
        exe = shutil.which(tool)
        first = ''
        if exe:
            try:
                proc = subprocess.run(
                    [exe, '--version'], capture_output=True, text=True,
                    timeout=5, check=False,
                )
                first = ((proc.stdout or proc.stderr).splitlines() or [''])[0]
            except (OSError, subprocess.SubprocessError):
                first = ''
        h.update(f'{tool}:{first}\0'.encode('utf-8'))
    return h.hexdigest()


def _get_entry(s: store_mod.Store, entry_id: str) -> todo_v2.Entry:
    return s.todo.get(entry_id) or todo_v2.Entry(id=entry_id)


def _resolve_tdd_corpus_stage(
    dpath: Path,
    entry_id: str,
    corpus: str,
    stage: str,
    parent_workflow_id: str = '',
) -> tuple[str, str]:
    """Resolve corpus/stage: explicit first, else todo when child of Fix/EDD, else global."""
    if corpus:
        return store_mod.canonical_corpus_name(corpus), stage
    if parent_workflow_id and dpath.exists():
        with store_mod.Store(dpath) as s:
            entry = s.todo.get(entry_id) if entry_id else None
            if entry is not None and entry.corpus:
                return entry.corpus, stage or entry.stage
    return '', ''


def _reopen_entry(s: store_mod.Store, entry_id: str) -> None:
    """Force *entry_id* back to ``open`` in *s*."""
    cur = s.todo.get(entry_id)
    if cur is not None and cur.status != 'open':
        s.todo.mark_reopen(entry_id)


def _make_sink(s: store_mod.Store, unit_key: str) -> events.EventSink:
    wf_id, run_id, _attempt = _activity_meta()
    return events.EventSink(
        store=s,
        run_id=run_id,
        workflow_id=wf_id,
        unit_key=unit_key,
    )


def _make_hb_bridge(handle: UnitHandle):
    """Bridge ``agent_runner.HeartbeatInfo`` to ``activity.heartbeat``."""
    def _on_hb(hb: Any) -> None:
        handle.heartbeat({
            'elapsed_s': round(float(getattr(hb, 'elapsed_s', 0.0)), 3),
            'last_tool_call': getattr(hb, 'last_tool_call', None),
            'output_lines': int(getattr(hb, 'output_lines', 0)),
            'output_bytes': int(getattr(hb, 'output_bytes', 0)),
            'idle_s': round(float(getattr(hb, 'idle_s', 0.0)), 3),
            'in_flight_tool': getattr(hb, 'in_flight_tool', None),
            'tool_calls': int(getattr(hb, 'tool_calls', 0)),
            'state': str(getattr(hb, 'state', 'waiting_model') or 'waiting_model'),
        })
    return _on_hb


def _safe_agent_name(agent: str, *, role: str | None = None, repo_root: Path | None = None) -> str:
    try:
        fn = agent_mod.agent_name
        params = inspect.signature(fn).parameters
        kwargs: dict[str, Any] = {}
        if role is not None and 'role' in params:
            kwargs['role'] = role
        if repo_root is not None and 'repo_root' in params:
            kwargs['repo_root'] = repo_root
        return fn(agent or None, **kwargs)
    except Exception:
        return agent or 'agent'


# ── Activity 1: u_tdd_select_entry ───────────────────────────────────────

@activity.defn(name=ACT_TDD_SELECT_ENTRY)
def u_tdd_select_entry(inp: TddSelectInput) -> TddSelectResult:
    """Select next open dispatchable todo entry (or focus entry) via Store."""
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    wf_id, run_id, _ = _activity_meta()
    run_key = inp.run_key or run_id or wf_id or 'local'
    unit_key = f'tdd:select:{run_key}:{inp.iteration}'

    with store_mod.Store(dpath) as s:
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='tdd_select_entry', attempt=1)
        try:
            entries = s.todo.list_all()
        except todo_v2.TodoFormatError as exc:
            log.action(f'todo format error: {exc}', action=Action.ERROR)
            res = TddSelectResult(has_entry=False, outcome='abort', reason=str(exc))
            events.emit_unit_finish(sink, unit_key, status='failed', result=asdict(res))
            return res

        entry: todo_v2.Entry | None
        if inp.focus_entry_id:
            entry = next((e for e in entries if e.id == inp.focus_entry_id), None)
            if entry is None:
                log.action(f'focus entry not found: {inp.focus_entry_id}', action=Action.ERROR)
                res = TddSelectResult(
                    has_entry=False,
                    outcome='abort',
                    reason=f'focus entry not found: {inp.focus_entry_id}',
                )
                events.emit_unit_finish(sink, unit_key, status='failed', result=asdict(res))
                return res
            if entry.status != 'open':
                res = TddSelectResult(
                    has_entry=False,
                    outcome='exit',
                    entry_id=entry.id,
                    reason=f'entry {entry.id} status={entry.status}',
                )
                events.emit_unit_finish(sink, unit_key, status='completed', result=asdict(res))
                return res
        else:
            tests_root = (root / 'tests') if (root / 'tests').is_dir() else None
            entry = None
            if inp.prefer_entry_id:
                pref = next(
                    (e for e in entries if e.id == inp.prefer_entry_id and e.status == 'open'),
                    None,
                )
                if pref is not None:
                    entry = tdd_mods._dispatchable_open([pref], tests_root=tests_root)
            if entry is None:
                entry = tdd_mods._dispatchable_open(entries, tests_root=tests_root)
            if entry is None:
                res = TddSelectResult(
                    has_entry=False,
                    outcome='exit',
                    reason='no open dispatchable entries',
                )
                events.emit_unit_finish(sink, unit_key, status='completed', result=asdict(res))
                return res
            if entry.kind == 'requirement':
                res = TddSelectResult(
                    has_entry=False,
                    outcome='exit',
                    entry_id=entry.id,
                    reason=f'{entry.id} is requirement (manual confirmation required)',
                )
                events.emit_unit_finish(sink, unit_key, status='completed', result=asdict(res))
                return res

        head_before = _safe_git_head(root)
        ekind = 'unit' if entry.kind in ('unit', 'unit_test') else 'default'
        ftype = getattr(entry.fail_type, 'value', str(entry.fail_type))
        policy = edd_config.load_tdd_flow_policy(root)
        src_dirty = False
        if (root / '.git').exists():
            gs_sel = git_status_all(root)
            src_dirty = any(
                gs_sel['by_type'][k]['src']['all']
                for k in ('modified', 'untracked', 'deleted', 'staged')
            )
        baseline_open = (
            {}
            if src_dirty
            else {
                e.id: [sorted(e.configs), getattr(e.fail_type, 'value', str(e.fail_type))]
                for e in entries
                if e.status == 'open'
            }
        )
        res = TddSelectResult(
            has_entry=True,
            outcome='next',
            entry_id=entry.id,
            entry_kind=ekind,
            test_name=entry.test or entry.id,
            fail_type=ftype,
            configs=list(entry.configs),
            head_before=head_before,
            codereview_enabled=bool(policy['codereview_enabled']),
            codereview_max_rejects=int(policy['codereview_max_rejects']),
            repair_test_case_enabled=bool(policy['repair_test_case_enabled']),
            baseline_open=baseline_open,
            baseline_open_captured=True,
        )
        events.emit_unit_finish(sink, unit_key, status='completed', result=asdict(res))
        return res


# ── Activity 2: u_tdd_agent_fix ──────────────────────────────────────────

def _tdd_fix_can_skip(
    db_path: Path,
    root: Path,
    unit_key: str,
    *,
    head_before: str,
    supervisor_hint: str,
) -> bool:
    """Only replay cached u_tdd_agent_fix when the live worktree and context match."""
    with store_mod.Store(db_path) as s:
        existing = s.units.get_completed(unit_key)
    if existing is None:
        return False
    res = existing.get('result')
    if not isinstance(res, dict) or res.get('outcome') != 'next':
        return False
    if supervisor_hint.strip():
        wf_id, _, _ = _activity_meta()
        if not wf_id or existing.get('workflow_id') != wf_id:
            return False
    if (root / '.git').exists():
        cur_head = head_before or _safe_git_head(root)
        cached_head = str(res.get('head_before') or '')
        if cached_head and cur_head and cached_head != cur_head:
            return False
        cached_wh = str(res.get('src_worktree_hash') or '')
        if not res.get('verify_only') and cached_wh and worktree_hash(root, 'src') != cached_wh:
            return False
    return True


@activity.defn(name=ACT_TDD_AGENT_FIX)
def u_tdd_agent_fix(inp: TddFixInput) -> TddFixResult:
    """Run fixer agent + ``check_new_tests`` + report contract parsing (C1/C4).

    Never commits ``src/`` and never launches ``repair-test-case``; on
    ``conclusion == 'need_help'``, returns ``outcome='need_help'`` so
    ``TddWorkflow`` dispatches :func:`u_tdd_repair_test`.
    """
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    unit_key = f'tdd:fix:{inp.entry_id}:{inp.attempt}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='tdd_agent_fix', attempt=inp.attempt)
        entry = _get_entry(s, inp.entry_id)
        head_before = inp.head_before or _safe_git_head(root)
        tests_before = tdd_mod.tests_snapshot(root) if (root / '.git').exists() else {}
        pre_dirty_tests: list[str] = []
        if (root / '.git').exists():
            gs_pre = git_status_all(root)
            pre_dirty_tests = sorted(
                gs_pre['by_type']['modified']['tests']['all']
                + gs_pre['by_type']['deleted']['tests']['all']
            )

        log_path = root / 'tdd_log' / f'tdd_{log.file_ts()}_{entry.id}.log'
        hb_bridge = _make_hb_bridge(handle)
        handle.heartbeat({'phase': 'agent_start', 'entry_id': entry.id})

        if inp.dry_run:
            rc = 0
        else:
            prompt = tdd_mod.build_task(entry, root)
            hint = inp.supervisor_hint.strip()
            if hint:
                prompt = f'## Supervisor 干预与定位提示\n{hint}\n\n{prompt}'
            with events.use_sink(sink):
                try:
                    run_kwargs: dict[str, Any] = {
                        'agent': inp.agent or None,
                        'continue_session': False,
                        'log_path': log_path,
                        'timeout': inp.agent_timeout if inp.agent_timeout > 0 else None,
                        'on_heartbeat': hb_bridge,
                        'heartbeat_interval': inp.heartbeat_interval,
                        'event_sink': sink,
                    }
                    if 'role' in inspect.signature(agent_mod.run).parameters:
                        run_kwargs['role'] = 'tdd'
                    rc = agent_mod.run(
                        prompt,
                        f'tdd fix {entry.id}',
                        root,
                        **run_kwargs,
                    )
                except agent_mod.AgentCallFailed as exc:
                    _reopen_entry(s, entry.id)
                    out = asdict(TddFixResult(
                        outcome='agent_failed',
                        head_before=head_before,
                        reason=str(exc),
                    ))
                    events.emit_unit_finish(sink, unit_key, status='failed', result=out)
                    return UnitResult(
                        unit_key=unit_key,
                        status=UnitStatus.FAILED.value,
                        data=out,
                    )

        if rc != 0:
            _reopen_entry(s, entry.id)
            out = asdict(TddFixResult(
                outcome='agent_failed',
                head_before=head_before,
                reason=f'rc={rc}',
            ))
            events.emit_unit_finish(sink, unit_key, status='failed', result=out)
            return UnitResult(
                unit_key=unit_key,
                status=UnitStatus.FAILED.value,
                data=out,
            )

        # check_new_tests (must stay inside u_tdd_agent_fix so tests_before stays LOCAL)
        if (root / '.git').exists():
            created = tdd_mod.new_test_files(root, tests_before)
            if created:
                log.action(
                    f'{entry.id} created {len(created)} tests/ file(s) — '
                    f'stopping round and preserving them: {created[:10]}',
                    action=Action.FAIL,
                )
                _reopen_entry(s, entry.id)
                out = asdict(TddFixResult(
                    outcome='exit',
                    head_before=head_before,
                    reason=f'created {len(created)} tests/ file(s): {created[:10]}',
                ))
                events.emit_unit_finish(sink, unit_key, status='completed', result=out)
                return out

        # Report contract validation (NO hidden git commit, NO second agent!)
        rpath = report_mod.report_path(root, entry.id)
        rep, errs = report_mod.validate_report_file(rpath, entry.id, root=root)
        verify_only = False
        if errs:
            if (rep and rep.get('conclusion') == 'fixed'
                    and errs == ['files_changed must be a non-empty list']):
                verify_only = True
            else:
                for e in errs:
                    log.action(f'{e}', action=Action.FAIL)
                _reopen_entry(s, entry.id)
                out = asdict(TddFixResult(
                    outcome='retry',
                    conclusion=str((rep or {}).get('conclusion', '')),
                    head_before=head_before,
                    report=rep,
                    reason='; '.join(errs),
                ))
                events.emit_unit_finish(sink, unit_key, status='completed', result=out)
                return out

        conclusion = str(rep['conclusion'])
        src_wh = worktree_hash(root, 'src') if (root / '.git').exists() else ''
        tests_wh = worktree_hash(root, 'tests') if (root / '.git').exists() else ''

        if conclusion == 'need_help':
            declared_src = [
                f for f in (rep.get('files_changed') or [])
                if isinstance(f, str) and f.startswith('src/')
            ]
            src_dirty: set[str] = set()
            if declared_src and (root / '.git').exists():
                gs = git_status_all(root)
                by_type = gs.get('by_type', {})
                src_dirty = set(
                    by_type.get('modified', {}).get('src', {}).get('all', [])
                    + by_type.get('deleted', {}).get('src', {}).get('all', [])
                    + by_type.get('untracked', {}).get('src', {}).get('all', [])
                )
            need_help_src_fixed = any(f in src_dirty for f in declared_src)
            out = asdict(TddFixResult(
                outcome='need_help',
                conclusion='need_help',
                head_before=head_before,
                report=rep,
                verify_only=False,
                need_help_src_fixed=need_help_src_fixed,
                src_worktree_hash=src_wh,
                tests_worktree_hash=tests_wh,
                preexisting_dirty_tests=pre_dirty_tests,
                reason='need_help',
            ))
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        if conclusion != 'fixed':
            _reopen_entry(s, entry.id)
            rc_summary = str((rep or {}).get('root_cause') or '').strip().splitlines()
            rc_first = rc_summary[0][:240] if rc_summary else ''
            reason = f'conclusion={conclusion}: {rc_first}' if rc_first else f'conclusion={conclusion}'
            out = asdict(TddFixResult(
                outcome='retry',
                conclusion=conclusion,
                head_before=head_before,
                report=rep,
                src_worktree_hash=src_wh,
                tests_worktree_hash=tests_wh,
                reason=reason,
            ))
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        out = asdict(TddFixResult(
            outcome='next',
            conclusion='fixed',
            head_before=head_before,
            report=rep,
            verify_only=verify_only,
            need_help_src_fixed=False,
            src_worktree_hash=src_wh,
            tests_worktree_hash=tests_wh,
            preexisting_dirty_tests=pre_dirty_tests,
        ))
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    eff_corpus, eff_stage = _resolve_tdd_corpus_stage(
        dpath, inp.entry_id, inp.corpus, inp.stage, inp.parent_workflow_id,
    )
    unit_res = run_unit(
        unit_key,
        _body,
        kind='tdd_agent_fix',
        db_path=dpath,
        repo_root=root,
        heartbeat_interval_s=0,
        skip_if_completed=_tdd_fix_can_skip(
            dpath,
            root,
            unit_key,
            head_before=inp.head_before,
            supervisor_hint=inp.supervisor_hint,
        ),
        corpus=eff_corpus,
        stage=eff_stage,
        parent_workflow_id=inp.parent_workflow_id,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    return TddFixResult(**{k: v for k, v in data.items() if k in TddFixResult.__dataclass_fields__})


# ── Activity 3: u_tdd_repair_test ────────────────────────────────────────

@activity.defn(name=ACT_TDD_REPAIR_TEST)
def u_tdd_repair_test(inp: TddRepairInput) -> TddRepairResult:
    """Conditional repair-test-case agent on ``need_help`` (C4).

    Validates declared ``src/`` changes (leaving them uncommitted until
    targeted + full regression gates pass), restores only newly weakened
    ``tests/`` files, then dispatches ``repair-test-case``.
    """
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    unit_key = f'tdd:repair:{inp.entry_id}:{inp.attempt}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='tdd_repair_test', attempt=inp.attempt)
        entry = _get_entry(s, inp.entry_id)

        src_committed = False
        commit_sha = ''
        if inp.need_help_src_fixed and not inp.dry_run:
            declared_src = [
                f for f in ((inp.report or {}).get('files_changed') or [])
                if isinstance(f, str) and f.startswith('src/')
            ]
            if not declared_src:
                _reopen_entry(s, entry.id)
                out = asdict(TddRepairResult(
                    outcome='retry',
                    src_committed=False,
                    reason='need_help_src_fixed set without declared src/ files_changed',
                ))
                events.emit_unit_finish(sink, unit_key, status='completed', result=out)
                return out
            if (root / '.git').exists():
                gs_src = git_status_all(root)
                by_type = gs_src.get('by_type', {})
                src_dirty = set(
                    by_type.get('modified', {}).get('src', {}).get('all', [])
                    + by_type.get('deleted', {}).get('src', {}).get('all', [])
                    + by_type.get('untracked', {}).get('src', {}).get('all', [])
                )
                if not any(f in src_dirty for f in declared_src):
                    _reopen_entry(s, entry.id)
                    out = asdict(TddRepairResult(
                        outcome='retry',
                        src_committed=False,
                        reason='declared src/ files_changed are not dirty in worktree',
                    ))
                    events.emit_unit_finish(sink, unit_key, status='completed', result=out)
                    return out

        # Roll back only tests/ modifications/deletions newly introduced by the fixer.
        if (root / '.git').exists():
            gs = git_status_all(root)
            pre_tests = set(inp.preexisting_dirty_tests or ())
            dirty_tests = [
                p for p in (
                    gs['by_type']['modified']['tests']['all']
                    + gs['by_type']['deleted']['tests']['all']
                )
                if p not in pre_tests
            ]
            if dirty_tests:
                git_checkout(root, dirty_tests)

        skill_path = root / '.github' / 'skills' / 'repair-test-case' / 'SKILL.md'
        try:
            skill_doc = skill_path.read_text(encoding='utf-8')
        except OSError:
            out = asdict(TddRepairResult(
                outcome='exit',
                src_committed=src_committed,
                git_commit=commit_sha,
                reason='repair-test-case SKILL.md missing',
            ))
            events.emit_unit_finish(sink, unit_key, status='completed', git_commit=commit_sha, result=out)
            return out

        root_cause_note = str((inp.report or {}).get('root_cause') or '').strip()
        cause_block = f'Reported root_cause: {root_cause_note}\n' if root_cause_note else ''
        prompt = (
            f"Repair the test case for entry {entry.id} following the "
            f"repair-test-case skill below. The fixer reported "
            f"conclusion=need_help; {cause_block}read "
            f"{report_mod.report_path(root, entry.id).relative_to(root).as_posix() if (root / '.git').exists() else f'tdd_log/{entry.id}_report.json'} "
            f"and the newest tdd_log/tdd_*_{entry.id}.log for details. "
            f"Repair ONLY the test infra (never src/, never "
            f"weaken the test), verify the test still FAILs for the "
            f"intended reason, then commit ONLY the repaired test file(s) "
            f"as: git commit -m \"test: {entry.id} — test-infra fix\" "
            f"(English message, no src/ files, no .mod artifacts). Do NOT "
            f"mark skip, do NOT touch the todo table.\n\n"
            f"===== repair-test-case SKILL.md =====\n{skill_doc}"
        )

        hb_bridge = _make_hb_bridge(handle)
        handle.heartbeat({'phase': 'repair_start', 'entry_id': entry.id})

        git_exists = (root / '.git').exists()
        head_before_repair = _safe_git_head(root) if git_exists else ''
        src_before_repair = worktree_hash(root, 'src') if git_exists else None
        scripts_before_repair = worktree_hash(root, 'scripts_v2') if git_exists else None
        blacklist_path = root / 'tests' / 'blacklist.json'
        blacklist_before = (
            blacklist_path.read_bytes()
            if (git_exists and blacklist_path.is_file()) else None
        )

        if inp.dry_run:
            rc = 0
        else:
            with events.use_sink(sink):
                try:
                    repair_kwargs: dict[str, Any] = {
                        'agent': inp.agent or None,
                        'continue_session': False,
                        'log_path': root / 'tdd_log' / f'tdd_{log.file_ts()}_repair_{entry.id}.log',
                        'timeout': inp.agent_timeout if inp.agent_timeout > 0 else None,
                        'on_heartbeat': hb_bridge,
                        'heartbeat_interval': inp.heartbeat_interval,
                        'event_sink': sink,
                    }
                    if 'role' in inspect.signature(agent_mod.run).parameters:
                        repair_kwargs['role'] = 'repair_test_case'
                    rc = agent_mod.run(
                        prompt,
                        f'repair test case {entry.id}',
                        root,
                        **repair_kwargs,
                    )
                except agent_mod.AgentCallFailed as exc:
                    _reopen_entry(s, entry.id)
                    out = asdict(TddRepairResult(
                        outcome='agent_failed',
                        src_committed=src_committed,
                        git_commit=commit_sha,
                        reason=str(exc),
                    ))
                    events.emit_unit_finish(sink, unit_key, status='failed', git_commit=commit_sha, result=out)
                    return UnitResult(
                        unit_key=unit_key,
                        status=UnitStatus.FAILED.value,
                        data=out,
                        git_commit=commit_sha,
                    )

        if rc != 0:
            _reopen_entry(s, entry.id)
            out = asdict(TddRepairResult(
                outcome='agent_failed',
                src_committed=src_committed,
                git_commit=commit_sha,
                reason=f'repair rc={rc}',
            ))
            events.emit_unit_finish(sink, unit_key, status='failed', git_commit=commit_sha, result=out)
            return UnitResult(
                unit_key=unit_key,
                status=UnitStatus.FAILED.value,
                data=out,
                git_commit=commit_sha,
            )

        if git_exists:
            violated: list[str] = []
            if src_before_repair is not None and worktree_hash(root, 'src') != src_before_repair:
                violated.append('src/')
            if (scripts_before_repair is not None
                    and worktree_hash(root, 'scripts_v2') != scripts_before_repair):
                violated.append('scripts_v2/')
            blacklist_after = blacklist_path.read_bytes() if blacklist_path.is_file() else None
            if blacklist_after != blacklist_before:
                violated.append('tests/blacklist.json')
            head_now = _safe_git_head(root)
            if head_before_repair and head_now and head_now != head_before_repair:
                diff_res = git(root, 'diff', '--name-only', head_before_repair, head_now)
                for line in (diff_res.stdout or '').splitlines():
                    p = line.strip()
                    if p == 'tests/blacklist.json' or p.startswith('src/') or p.startswith('scripts_v2/'):
                        violated.append(p)
            if violated:
                _reopen_entry(s, entry.id)
                bad = ', '.join(dict.fromkeys(violated))
                out = asdict(TddRepairResult(
                    outcome='retry',
                    src_committed=False,
                    reason=f'repair agent modified out-of-scope path(s): {bad}',
                ))
                events.emit_unit_finish(sink, unit_key, status='completed', result=out)
                return out

        src_wh = worktree_hash(root, 'src') if (root / '.git').exists() else ''
        tests_wh = worktree_hash(root, 'tests') if (root / '.git').exists() else ''
        head_after = _safe_git_head(root) if (root / '.git').exists() else ''
        outcome = 'next' if inp.need_help_src_fixed else 'retry'
        out = asdict(TddRepairResult(
            outcome=outcome,
            src_committed=src_committed,
            git_commit=commit_sha,
            src_worktree_hash=src_wh,
            tests_worktree_hash=tests_wh,
            head_after=head_after,
        ))
        events.emit_unit_finish(sink, unit_key, status='completed', git_commit=commit_sha, result=out)
        return out

    eff_corpus, eff_stage = _resolve_tdd_corpus_stage(
        dpath, inp.entry_id, inp.corpus, inp.stage, inp.parent_workflow_id,
    )
    unit_res = run_unit(
        unit_key,
        _body,
        kind='tdd_repair_test',
        db_path=dpath,
        repo_root=root,
        heartbeat_interval_s=0,
        corpus=eff_corpus,
        stage=eff_stage,
        parent_workflow_id=inp.parent_workflow_id,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    return TddRepairResult(**{k: v for k, v in data.items() if k in TddRepairResult.__dataclass_fields__})


# ── Activity 4: u_tdd_git_guard ──────────────────────────────────────────

@activity.defn(name=ACT_TDD_GIT_GUARD)
def u_tdd_git_guard(inp: TddGitGuardInput) -> TddGitGuardResult:
    """Run ``tdd_mods.check_git_guard`` with explicit ``head_before`` & flags."""
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    unit_key = f'tdd:gitguard:{inp.entry_id}:{inp.attempt}:{inp.src_worktree_hash}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='tdd_git_guard', attempt=inp.attempt)

        wf_cfg = WorkflowConfig(
            repo_root=str(root),
            db_path=str(dpath),
            entry_id=inp.entry_id,
        )
        ctx = CtxShim.from_config(wf_cfg, store_inst=s)
        if ctx.entry is None:
            ctx.entry = _get_entry(s, inp.entry_id)
        ctx.head_before = inp.head_before
        ctx.verify_only = bool(inp.verify_only)
        ctx.need_help_src_fixed = bool(inp.need_help_src_fixed)
        ctx.report = inp.report
        ctx.preexisting_dirty_tests = set(inp.preexisting_dirty_tests or ())

        sig = tdd_mods.check_git_guard(ctx)
        if sig == NEXT:
            res = TddGitGuardResult(passed=True, outcome='next')
        elif sig == RETRY:
            _reopen_entry(s, inp.entry_id)
            res = TddGitGuardResult(passed=False, outcome='retry', reason='git guard failed')
        elif sig == EXIT:
            res = TddGitGuardResult(passed=False, outcome='exit', reason='hard git guard stop')
        elif sig == ABORT:
            res = TddGitGuardResult(passed=False, outcome='abort', reason='git guard abort')
        else:
            _reopen_entry(s, inp.entry_id)
            res = TddGitGuardResult(passed=False, outcome='retry', reason=f'unexpected signal {sig}')

        out = asdict(res)
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    eff_corpus, eff_stage = _resolve_tdd_corpus_stage(
        dpath, inp.entry_id, inp.corpus, inp.stage, inp.parent_workflow_id,
    )
    unit_res = run_unit(
        unit_key,
        _body,
        kind='tdd_git_guard',
        db_path=dpath,
        repo_root=root,
        corpus=eff_corpus,
        stage=eff_stage,
        parent_workflow_id=inp.parent_workflow_id,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    return TddGitGuardResult(**{k: v for k, v in data.items() if k in TddGitGuardResult.__dataclass_fields__})


_VERIFY_COUNT_KEYS = ('n_total', 'n_pass', 'n_fail', 'n_skip', 'n_cases')


# ── Activity 5: u_tdd_targeted_verify ────────────────────────────────────

@activity.defn(name=ACT_TDD_TARGETED_VERIFY)
def u_tdd_targeted_verify(inp: TddTargetedVerifyInput) -> TddVerifyResult:
    """Fast targeted verification: ``unit_pytest`` or single-case ``verify_regression``."""
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    unit_key = f'tdd:targeted:{inp.entry_id}:{inp.src_worktree_hash}:{inp.tests_worktree_hash}'
    env_hash = _verify_env_hash(root)

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='tdd_targeted_verify', attempt=1)
        handle.heartbeat({'phase': 'targeted_verify', 'entry_id': inp.entry_id})

        entry = _get_entry(s, inp.entry_id)
        with verify.capture_stats() as stats:
            if inp.entry_kind == 'unit':
                test_file = root / 'tests' / 'unit' / f'{inp.test_name or entry.id}.py'
                ok = bool(verify.verify_unit_test_passes(test_file))
            else:
                ok = bool(verify.verify_regression(entry, jobs=inp.jobs))

        count_kw = {k: stats[k] for k in _VERIFY_COUNT_KEYS if k in stats}
        if not ok:
            _reopen_entry(s, inp.entry_id)
            res = TddVerifyResult(passed=False, outcome='retry', reason='targeted verify failed', **count_kw)
        else:
            res = TddVerifyResult(passed=True, outcome='next', **count_kw)

        out = asdict(res)
        out['verify_env_hash'] = env_hash
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    eff_corpus, eff_stage = _resolve_tdd_corpus_stage(
        dpath, inp.entry_id, inp.corpus, inp.stage, inp.parent_workflow_id,
    )
    with store_mod.Store(dpath) as s:
        existing_tgt = s.units.get_completed(unit_key)
    tgt_res = existing_tgt.get('result') if existing_tgt is not None else None
    can_skip_tgt = (
        isinstance(tgt_res, dict)
        and tgt_res.get('passed') is True
        and tgt_res.get('verify_env_hash') == env_hash
    )
    unit_res = run_unit(
        unit_key,
        _body,
        kind='tdd_targeted_verify',
        db_path=dpath,
        repo_root=root,
        skip_if_completed=can_skip_tgt,
        corpus=eff_corpus,
        stage=eff_stage,
        parent_workflow_id=inp.parent_workflow_id,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    if unit_res.skipped and not data.get('passed'):
        with store_mod.Store(dpath) as s:
            _reopen_entry(s, inp.entry_id)
    return TddVerifyResult(**{k: v for k, v in data.items() if k in TddVerifyResult.__dataclass_fields__})


# ── Optional Activity: u_tdd_code_review ─────────────────────────────────

def _load_codereview_prompt(root: Path, *, entry_id: str, report: dict[str, Any] | None) -> str:
    """Assemble read-only code-review prompt from merged default_config.json + config.json."""
    template = ''
    for cand_root in (root, edd_config.PROJECT_ROOT):
        cfg = edd_config.load_root_config(cand_root, missing_ok=True)
        raw = (cfg.get('prompt') or {}).get('codereview')
        if isinstance(raw, list) and raw:
            template = '\n'.join(str(x) for x in raw)
            break
        if isinstance(raw, str) and raw.strip():
            template = raw
            break
    if not template:
        raise RuntimeError(f'prompt.codereview missing from config under {root}')
    rep = report or {}
    raw_files = rep.get('files_changed')
    files_changed = ', '.join(str(f) for f in raw_files) if isinstance(raw_files, list) and raw_files else '(unknown)'
    root_cause = str(rep.get('root_cause') or '(not provided)')
    return template.format(
        entry_id=entry_id,
        files_changed=files_changed,
        root_cause=root_cause,
    )


def _validate_codereview_report(review_path: Path, entry_id: str) -> tuple[dict[str, Any] | None, str]:
    """Validate strict JSON verdict written to ``tdd_log/<entry_id>_review.json``."""
    if not review_path.is_file():
        return None, f'missing codereview report: {review_path}'
    try:
        raw = json.loads(review_path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f'invalid codereview report JSON: {exc}'
    if not isinstance(raw, dict):
        return None, 'codereview report root must be a JSON object'
    if raw.get('schema_version') != 1:
        return None, 'codereview report schema_version must be 1'
    if raw.get('id') != entry_id:
        return None, f'codereview report id mismatch: {raw.get("id")!r} != {entry_id!r}'
    verdict = raw.get('verdict')
    if verdict not in ('approve', 'reject'):
        return None, f'codereview verdict must be approve or reject, got {verdict!r}'
    summary = raw.get('summary')
    if not isinstance(summary, str) or not summary.strip():
        return None, 'codereview summary must be a non-empty string'
    issues = raw.get('blocking_issues')
    if not isinstance(issues, list) or not all(isinstance(i, str) and i.strip() for i in issues):
        return None, 'codereview blocking_issues must be a list of non-empty strings'
    if verdict == 'reject' and not issues:
        return None, 'codereview verdict=reject requires non-empty blocking_issues'
    if verdict == 'approve' and issues:
        return None, 'codereview verdict=approve requires empty blocking_issues'
    return raw, ''


_CODEREVIEW_RO_SCOPES = ('src', 'tests', 'scripts_v2', 'configs')


def _snapshot_ro_scopes(root: Path, scopes: tuple[str, ...]) -> dict[str, str]:
    """Record non-destructive content hashes per read-only scope."""
    if not (root / '.git').exists():
        return {}
    return {sc: worktree_hash(root, sc) for sc in scopes}


def _save_codereview_violation_diff(
    root: Path,
    entry_id: str,
    scopes: tuple[str, ...],
) -> Path:
    """Persist workspace status and diff without resetting or deleting files."""
    out_dir = root / 'tdd_log'
    out_dir.mkdir(parents=True, exist_ok=True)
    diff_path = out_dir / f'codereview_violation_{entry_id}_{log.file_ts()}.diff'
    status_r = subprocess.run(
        ['git', '-C', str(root), 'status', '--porcelain', '--', *scopes],
        capture_output=True, text=True, check=False,
    )
    diff_r = subprocess.run(
        ['git', '-C', str(root), 'diff', 'HEAD', '--', *scopes],
        capture_output=True, text=True, check=False,
    )
    diff_path.write_text(
        f'# status\n{status_r.stdout}\n# diff HEAD\n{diff_r.stdout}',
        encoding='utf-8',
    )
    return diff_path


@activity.defn(name=ACT_TDD_CODE_REVIEW)
def u_tdd_code_review(inp: TddCodeReviewInput) -> TddCodeReviewResult:
    """Optional read-only review of uncommitted src/ diff before full regression."""
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    unit_key = f'tdd:codereview:{inp.entry_id}:{inp.attempt}:{inp.src_worktree_hash}'
    eff_corpus, eff_stage = _resolve_tdd_corpus_stage(
        dpath, inp.entry_id, inp.corpus, inp.stage, inp.parent_workflow_id,
    )

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='tdd_code_review', attempt=inp.attempt)
        handle.heartbeat({'phase': 'codereview', 'entry_id': inp.entry_id})
        review_agent = _safe_agent_name(inp.agent, role='codereview', repo_root=root)

        if inp.dry_run:
            res = TddCodeReviewResult(
                approved=True, outcome='next', verdict='approve', agent=review_agent, summary='dry-run',
            )
            out = asdict(res)
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        review_path = root / 'tdd_log' / f'{inp.entry_id}_review.json'
        if review_path.exists():
            review_path.unlink(missing_ok=True)
        git_exists = (root / '.git').exists()
        ro_before = _snapshot_ro_scopes(root, _CODEREVIEW_RO_SCOPES) if git_exists else {}

        hb_bridge = _make_hb_bridge(handle)
        log_path = root / 'tdd_log' / f'tdd_{log.file_ts()}_review_{inp.entry_id}.log'
        prompt = _load_codereview_prompt(root, entry_id=inp.entry_id, report=inp.report)

        def _changed_ro_scopes() -> list[str]:
            if not git_exists:
                return []
            return [
                sc for sc, old_h in ro_before.items()
                if worktree_hash(root, sc) != old_h
            ]

        with events.use_sink(sink):
            try:
                rev_kwargs: dict[str, Any] = {
                    'agent': inp.agent or None,
                    'continue_session': False,
                    'log_path': log_path,
                    'timeout': inp.agent_timeout if inp.agent_timeout > 0 else None,
                    'on_heartbeat': hb_bridge,
                    'heartbeat_interval': inp.heartbeat_interval,
                    'event_sink': sink,
                }
                if 'role' in inspect.signature(agent_mod.run).parameters:
                    rev_kwargs['role'] = 'codereview'
                rc = agent_mod.run(
                    prompt,
                    f'codereview {inp.entry_id}',
                    root,
                    **rev_kwargs,
                )
            except agent_mod.AgentCallFailed as exc:
                changed = _changed_ro_scopes()
                reason = str(exc)
                if changed:
                    diff_path = _save_codereview_violation_diff(
                        root, inp.entry_id, _CODEREVIEW_RO_SCOPES,
                    )
                    reason = (
                        f'read-only codereview violated workspace boundaries '
                        f'({", ".join(changed)}); diff saved to {diff_path}; '
                        f'halted without destructive rollback ({exc})'
                    )
                review_path.unlink(missing_ok=True)
                _reopen_entry(s, inp.entry_id)
                res = TddCodeReviewResult(
                    approved=False, outcome='agent_failed', agent=review_agent, reason=reason,
                )
                out = asdict(res)
                events.emit_unit_finish(sink, unit_key, status='failed', result=out)
                return out

        try:
            changed = _changed_ro_scopes()
            if changed:
                diff_path = _save_codereview_violation_diff(
                    root, inp.entry_id, _CODEREVIEW_RO_SCOPES,
                )
                _reopen_entry(s, inp.entry_id)
                res = TddCodeReviewResult(
                    approved=False,
                    outcome='agent_failed',
                    verdict='reject',
                    agent=review_agent,
                    reason=(
                        f'read-only codereview violated workspace boundaries '
                        f'({", ".join(changed)}); diff saved to {diff_path}; '
                        f'halted without destructive rollback'
                    ),
                )
            elif rc != 0:
                _reopen_entry(s, inp.entry_id)
                res = TddCodeReviewResult(
                    approved=False,
                    outcome='retry',
                    verdict='reject',
                    agent=review_agent,
                    reason=f'codereview agent rc={rc}',
                )
            else:
                rep, err = _validate_codereview_report(review_path, inp.entry_id)
                if rep is None:
                    _reopen_entry(s, inp.entry_id)
                    res = TddCodeReviewResult(
                        approved=False, outcome='retry', verdict='reject', agent=review_agent, reason=err,
                    )
                elif rep['verdict'] == 'approve':
                    res = TddCodeReviewResult(
                        approved=True,
                        outcome='next',
                        verdict='approve',
                        agent=review_agent,
                        summary=rep['summary'].strip(),
                    )
                else:
                    _reopen_entry(s, inp.entry_id)
                    issues = [s_.strip() for s_ in rep['blocking_issues']]
                    detail = '; '.join(issues[:5])
                    res = TddCodeReviewResult(
                        approved=False,
                        outcome='retry',
                        verdict='reject',
                        agent=review_agent,
                        blocking_issues=issues,
                        summary=rep['summary'].strip(),
                        reason=detail or rep['summary'].strip(),
                    )
        finally:
            review_path.unlink(missing_ok=True)

        out = asdict(res)
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    with store_mod.Store(dpath) as s:
        existing_rev = s.units.get_completed(unit_key)
    rev_res_data = existing_rev.get('result') if existing_rev is not None else None
    can_skip_rev = isinstance(rev_res_data, dict) and rev_res_data.get('approved') is True

    unit_res = run_unit(
        unit_key,
        _body,
        kind='tdd_code_review',
        db_path=dpath,
        repo_root=root,
        skip_if_completed=can_skip_rev,
        corpus=eff_corpus,
        stage=eff_stage,
        parent_workflow_id=inp.parent_workflow_id,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    if unit_res.skipped and not data.get('approved'):
        with store_mod.Store(dpath) as s:
            _reopen_entry(s, inp.entry_id)
    return TddCodeReviewResult(**{k: v for k, v in data.items() if k in TddCodeReviewResult.__dataclass_fields__})


# ── Activity 6: u_tdd_full_regression ────────────────────────────────────

@activity.defn(name=ACT_TDD_FULL_REGRESSION)
def u_tdd_full_regression(inp: TddFullRegInput) -> TddVerifyResult:
    """Full 4-config regression gate, cached by worktree hashes.

    Does NOT leave ``entry_id`` marked ``done`` in ``Store`` prematurely —
    ``u_tdd_commit_src`` owns the atomic ``git commit`` + ``todo=done`` +
    ``units=completed`` transaction so a crash before commit never strands
    a ``done`` entry with an uncommitted ``src/`` fix.
    """
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    unit_key = f'tdd:fullreg:{inp.entry_id}:{inp.src_worktree_hash}:{inp.tests_worktree_hash}'
    env_hash = _verify_env_hash(root)

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='tdd_full_regression', attempt=1)
        handle.heartbeat({'phase': 'full_regression', 'entry_id': inp.entry_id})

        # Track failing configs and fail_type per open entry before full regression
        # so untested placeholders (open with configs=[] and fail_type='OTHER') or
        # newly failing configs cannot disguise a regression as "already open",
        # while pre-existing open(configs=[], fail_type='DIFF') entries stay ignored
        # if focused regression did not touch them.
        if inp.baseline_open is not None:
            before_open = {
                str(eid): (set(spec[0]), str(spec[1]))
                for eid, spec in inp.baseline_open.items()
                if isinstance(spec, (list, tuple)) and len(spec) == 2
            }
        else:
            before_open = {
                e.id: (set(e.configs), e.fail_type)
                for e in s.todo.list_all()
                if e.status == 'open'
            }
        ignored_open = set(inp.ignored_open_ids)
        def _rejects_fix(cfg_results) -> bool:
            # A finished configuration already decides the gate when the
            # focused entry still fails in it, or a test that was not open
            # (in that configuration) fails: the loop below would report
            # exactly that, and the configurations still to run cannot undo
            # it.  A failure the entry list already carried stays ignored,
            # as it is below.  SKIP (blacklisted) is not a failure.
            for r in cfg_results:
                if r.status in ('PASS', 'SKIP', 'NOT_FOUND'):
                    continue
                if r.test == inp.entry_id:
                    return True
                if r.test in ignored_open:
                    continue
                prev = before_open.get(r.test)
                if prev is None or r.config not in prev[0]:
                    return True
                if not prev[0] and prev[1] == 'OTHER':
                    return True
            return False

        sig_params = inspect.signature(verify.run_full_regression).parameters
        fullreg_kw: dict[str, Any] = {'jobs': inp.jobs, 'todo_path': dpath}
        if 'stop_after_config' in sig_params:
            fullreg_kw['stop_after_config'] = _rejects_fix
        passed_keep_open: set[str] = set()
        uses_keep_open = (
            'keep_open_ids' in sig_params
            and (
                not hasattr(verify, 'sync_todo_v2_from_results')
                or 'passed_ids' in inspect.signature(verify.sync_todo_v2_from_results).parameters
            )
        )
        if uses_keep_open:
            fullreg_kw['keep_open_ids'] = {inp.entry_id}
            fullreg_kw['passed_ids'] = passed_keep_open
        if 'expected_configs' in sig_params and hasattr(verify, 'expected_build_configs'):
            fullreg_kw['expected_configs'] = verify.expected_build_configs()
        with verify.capture_stats() as stats:
            ret = verify.run_full_regression(**fullreg_kw)

        newly_broken: list[str] = []
        pending: list[str] = []
        for e in s.todo.list_all():
            if e.status == 'pending':
                pending.append(e.id)
            if e.status != 'open' or e.id == inp.entry_id or e.id in ignored_open:
                continue
            prev = before_open.get(e.id)
            if prev is None:
                newly_broken.append(e.id)
                continue
            prev_cfgs, prev_fail_type = prev
            if set(e.configs) - prev_cfgs:
                newly_broken.append(e.id)
            elif not prev_cfgs and prev_fail_type == 'OTHER' and e.fail_type != 'OTHER':
                newly_broken.append(e.id)
        newly_broken.sort()
        cur = s.todo.get(inp.entry_id)
        entry_verified = (
            inp.entry_id in passed_keep_open
            if uses_keep_open
            else (cur is not None and cur.status == 'done')
        )
        if cur is not None and cur.status == 'done':
            # Only commit_src may close this entry durably.
            _reopen_entry(s, inp.entry_id)
        reason = ''
        if newly_broken:
            reason = f'full regression broke other test(s): {", ".join(newly_broken[:5])}'
        elif not entry_verified:
            reason = 'entry not verified by full regression'
        elif pending:
            reason = f'full regression left tests unverified: {", ".join(pending[:5])}'
        elif ret is False:
            reason = 'full regression returned False'
        passed = not reason

        count_kw = {k: stats[k] for k in _VERIFY_COUNT_KEYS if k in stats}
        res = (
            TddVerifyResult(passed=True, outcome='next', **count_kw)
            if passed
            else TddVerifyResult(passed=False, outcome='retry', reason=reason, **count_kw)
        )
        out = asdict(res)
        out['verify_env_hash'] = env_hash
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    eff_corpus, eff_stage = _resolve_tdd_corpus_stage(
        dpath, inp.entry_id, inp.corpus, inp.stage, inp.parent_workflow_id,
    )
    with store_mod.Store(dpath) as s:
        existing_fullreg = s.units.get_completed(unit_key)
    fullreg_res = existing_fullreg.get('result') if existing_fullreg is not None else None
    can_skip_fullreg = (
        isinstance(fullreg_res, dict)
        and fullreg_res.get('passed') is True
        and fullreg_res.get('verify_env_hash') == env_hash
    )
    unit_res = run_unit(
        unit_key,
        _body,
        kind='tdd_full_regression',
        db_path=dpath,
        repo_root=root,
        skip_if_completed=can_skip_fullreg,
        corpus=eff_corpus,
        stage=eff_stage,
        parent_workflow_id=inp.parent_workflow_id,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    if unit_res.skipped and not data.get('passed'):
        with store_mod.Store(dpath) as s:
            _reopen_entry(s, inp.entry_id)
    return TddVerifyResult(**{k: v for k, v in data.items() if k in TddVerifyResult.__dataclass_fields__})


# ── Activity 7: u_tdd_commit_src ─────────────────────────────────────────

@activity.defn(name=ACT_TDD_COMMIT_SRC)
def u_tdd_commit_src(inp: TddCommitInput) -> TddCommitResult:
    """Commit ``src/`` with ``ALForce-Unit`` trailer + atomic Store.tx().

    In a SINGLE ``Store.tx()``, marks ``todo`` ``done`` and ``units``
    ``completed``, then removes the report file.
    """
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    unit_key = f'tdd:commit:{inp.entry_id}:{inp.attempt}'
    needs_commit = not inp.dry_run and not inp.verify_only and not inp.need_help_src_fixed

    with store_mod.Store(dpath) as s:
        entry = _get_entry(s, inp.entry_id)
        existing = s.units.get_completed(unit_key)
        if existing is not None:
            data = dict(existing.get('result') or {})
            prev_hash = str(data.get('src_worktree_hash', ''))
            hash_matches = (
                (prev_hash == inp.src_worktree_hash)
                if inp.src_worktree_hash
                else (not prev_hash)
            )
            if (data.get('marked_done')
                    and (not needs_commit or data.get('committed'))
                    and entry.status == 'done'
                    and hash_matches):
                data['skipped'] = True
                return TddCommitResult(
                    **{k: v for k, v in data.items() if k in TddCommitResult.__dataclass_fields__}
                )

        wf_id, run_id, attempt_no = _activity_meta()
        eff_corpus, eff_stage = _resolve_tdd_corpus_stage(
            dpath, inp.entry_id, inp.corpus, inp.stage, inp.parent_workflow_id,
        )
        exec_id = s.units.start(
            unit_key,
            workflow_id=wf_id,
            run_id=run_id,
            kind='tdd_commit_src',
            attempt=attempt_no,
            corpus=eff_corpus,
            stage=eff_stage,
            parent_workflow_id=inp.parent_workflow_id,
        )
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='tdd_commit_src', attempt=inp.attempt)

        try:
            entry = _get_entry(s, inp.entry_id)
            committed = False
            commit_sha = ''
            commit_err = ''
            if inp.verify_only and not inp.dry_run and (root / '.git').exists():
                gs = git_status_all(root)
                by_type = gs.get('by_type', {})
                dirty_src = (
                    by_type.get('modified', {}).get('src', {}).get('all', [])
                    + by_type.get('deleted', {}).get('src', {}).get('all', [])
                    + by_type.get('untracked', {}).get('src', {}).get('all', [])
                )
                if dirty_src:
                    res = TddCommitResult(
                        committed=False,
                        marked_done=False,
                        git_commit='',
                        report_removed=False,
                        reason=f'verify_only requires clean src/ worktree: {dirty_src[:10]}',
                        skipped=False,
                    )
                    res_fail = {**asdict(res), 'src_worktree_hash': inp.src_worktree_hash}
                    with s.tx():
                        _reopen_entry(s, inp.entry_id)
                        s.units.finish(
                            unit_key,
                            exec_id=exec_id,
                            status=UnitStatus.COMPLETED.value,
                            result=res_fail,
                            git_commit='',
                            corpus=eff_corpus,
                            stage=eff_stage,
                            parent_workflow_id=inp.parent_workflow_id,
                        )
                    events.emit_unit_finish(
                        sink,
                        unit_key,
                        status='completed',
                        git_commit='',
                        result=res_fail,
                    )
                    return res

            drift_reason = ''
            if needs_commit and inp.src_worktree_hash and (root / '.git').exists():
                cur_src_wh = worktree_hash(root, 'src')
                if cur_src_wh != inp.src_worktree_hash:
                    drift_reason = (
                        'src/ worktree changed after verification '
                        f'(expected {inp.src_worktree_hash[:12]}, got {cur_src_wh[:12]}) '
                        '— re-verification required'
                    )
            if drift_reason:
                res = TddCommitResult(
                    committed=False,
                    marked_done=False,
                    git_commit='',
                    report_removed=False,
                    reason=drift_reason,
                    skipped=False,
                )
                res_fail = {**asdict(res), 'src_worktree_hash': inp.src_worktree_hash}
                with s.tx():
                    _reopen_entry(s, inp.entry_id)
                    s.units.finish(
                        unit_key,
                        exec_id=exec_id,
                        status=UnitStatus.COMPLETED.value,
                        result=res_fail,
                        git_commit='',
                        corpus=eff_corpus,
                        stage=eff_stage,
                        parent_workflow_id=inp.parent_workflow_id,
                    )
                events.emit_unit_finish(
                    sink,
                    unit_key,
                    status='completed',
                    git_commit='',
                    result=res_fail,
                )
                return res
            if needs_commit:
                me = git_config_user_name(root)
                aname = _safe_agent_name(inp.agent, role='tdd', repo_root=root)
                files_changed = (inp.report or {}).get('files_changed')
                committed, commit_err = tdd_mod.commit_src_with_output(
                    root,
                    entry,
                    f'{me}/{aname}',
                    files_changed=files_changed,
                    unit_key=unit_key,
                )
                if committed:
                    commit_sha = _safe_git_head(root)
                else:
                    log.action(
                        'commit failed — reopening todo entry; src/ left uncommitted',
                        action=Action.WARN,
                    )

            if needs_commit and not committed:
                if (commit_err.startswith('no dirty src/ files')
                        or commit_err.startswith('no declared src/ files')
                        or commit_err.startswith('undeclared dirty src/')):
                    reason = f'git commit src/ failed: {commit_err[:1500]}'
                else:
                    reason = (
                        'git commit src/ failed (pre-commit rejected; existing src/ edits '
                        'remain uncommitted in worktree — fix the gate error on top of them '
                        f'and include all modified src/ files in report.files_changed): {commit_err[:1500]}'
                    )
                res = TddCommitResult(
                    committed=False,
                    marked_done=False,
                    git_commit='',
                    report_removed=False,
                    reason=reason,
                    skipped=False,
                )
                with s.tx():
                    _reopen_entry(s, inp.entry_id)
                    s.units.finish(
                        unit_key,
                        exec_id=exec_id,
                        status=UnitStatus.COMPLETED.value,
                        result=asdict(res),
                        git_commit='',
                        corpus=eff_corpus,
                        stage=eff_stage,
                        parent_workflow_id=inp.parent_workflow_id,
                    )
                events.emit_unit_finish(
                    sink,
                    unit_key,
                    status='completed',
                    git_commit='',
                    result=asdict(res),
                )
                return res

            res = TddCommitResult(
                committed=committed,
                marked_done=True,
                git_commit=commit_sha,
                report_removed=False,
                skipped=False,
            )

            res_payload = asdict(res)
            res_payload['src_worktree_hash'] = inp.src_worktree_hash

            # Single atomic transaction: todo=done + units=completed
            with s.tx():
                if s.todo.get(inp.entry_id) is not None:
                    s.todo.mark_done(inp.entry_id)
                s.units.finish(
                    unit_key,
                    exec_id=exec_id,
                    status=UnitStatus.COMPLETED.value,
                    result=res_payload,
                    git_commit=commit_sha,
                    corpus=eff_corpus,
                    stage=eff_stage,
                    parent_workflow_id=inp.parent_workflow_id,
                )

            # Delete consumed report file (durable record lives in tdd_log/)
            rpath = report_mod.report_path(root, inp.entry_id)
            if rpath.exists() and not inp.dry_run:
                report_mod.remove_report(root, inp.entry_id, consumed_path=rpath)
                res.report_removed = True

            res_payload['report_removed'] = res.report_removed
            events.emit_unit_finish(
                sink,
                unit_key,
                status='completed',
                git_commit=commit_sha,
                result=res_payload,
            )
            return res
        except Exception as exc:
            s.units.finish(
                unit_key,
                exec_id=exec_id,
                status=UnitStatus.FAILED.value,
                result={'error': str(exc)},
                corpus=eff_corpus,
                stage=eff_stage,
                parent_workflow_id=inp.parent_workflow_id,
            )
            events.emit_unit_finish(
                sink,
                unit_key,
                status='failed',
                result={'error': str(exc)},
            )
            raise


TDD_ACTIVITIES = [
    u_tdd_select_entry,
    u_tdd_agent_fix,
    u_tdd_repair_test,
    u_tdd_git_guard,
    u_tdd_targeted_verify,
    u_tdd_code_review,
    u_tdd_full_regression,
    u_tdd_commit_src,
]
