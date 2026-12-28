"""Temporal ``TddWorkflow`` — fine-grained 7-unit TDD orchestration (Plan §2.2A).

Strictly sandbox-safe: imports only stdlib, ``temporalio``, ``orch.signals``,
and ``orch.tdd_types``.  All I/O, git operations, SQLite access, and agent
invocations happen inside the 7 activities in ``orch.tdd_activities``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, TypeVar

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, CancelledError

from .signals import (
    ACT_WF_LIFECYCLE,
    AbortPayload,
    QUERY_STATUS,
    SIGNAL_ABORT,
    SIGNAL_REQUEST_STOP,
    StopPayload,
    WorkflowLifecycleInput,
    WorkflowStatus,
)
from .tdd_types import (
    ACT_RECONCILE_CRASH,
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
    TddWorkflowInput,
    TddWorkflowResult,
)

T = TypeVar('T')

AGENT_EXIT_CODE = 75
PAUSE_EXIT_CODE = 76


@workflow.defn(name='TddWorkflow')
class TddWorkflow:
    """Fine-grained 7-unit TDD fix workflow with clean stop, abort, and resume."""

    def __init__(self) -> None:
        self._status: str = WorkflowStatus.RUNNING.value
        self._iteration: int = 0
        self._current_entry: str = ''
        self._current_unit: str = ''
        self._stop_requested: bool = False
        self._stop_reason: str = ''
        self._abort_requested: bool = False
        self._abort_reason: str = ''
        self._completed_entries: list[str] = []
        self._reason: str = ''
        self._active_handle: workflow.ActivityHandle[Any] | None = None

    @workflow.signal(name=SIGNAL_REQUEST_STOP)
    def request_stop(self, payload: StopPayload | None = None) -> None:
        """Cooperatively pause at the next clean unit boundary."""
        self._stop_requested = True
        self._stop_reason = payload.reason if payload else ''

    @workflow.signal(name=SIGNAL_ABORT)
    def abort(self, payload: AbortPayload | None = None) -> None:
        """Abort immediately and cancel any active unit activity."""
        self._abort_requested = True
        self._abort_reason = payload.reason if payload else ''
        if self._active_handle is not None and not self._active_handle.done():
            self._active_handle.cancel()

    @workflow.query(name=QUERY_STATUS)
    def status(self) -> dict[str, Any]:
        """Return live workflow progress snapshot."""
        return {
            'status': self._status,
            'iteration': self._iteration,
            'current_entry': self._current_entry,
            'current_unit': self._current_unit,
            'stop_requested': self._stop_requested,
            'abort_requested': self._abort_requested,
            'completed_entries': list(self._completed_entries),
            'reason': self._reason,
        }

    async def _run_act(
        self,
        name: str,
        arg: Any,
        result_type: type[T],
        *,
        start_to_close_s: float,
        heartbeat_timeout_s: float | None = None,
        max_attempts: int = 3,
    ) -> T:
        self._current_unit = name
        handle: workflow.ActivityHandle[T] = workflow.start_activity(
            name,
            arg,
            result_type=result_type,
            start_to_close_timeout=timedelta(seconds=max(1.0, float(start_to_close_s))),
            heartbeat_timeout=(
                timedelta(seconds=max(1.0, float(heartbeat_timeout_s)))
                if heartbeat_timeout_s is not None and heartbeat_timeout_s > 0
                else None
            ),
            retry_policy=RetryPolicy(maximum_attempts=max(1, int(max_attempts))),
            cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
        )
        self._active_handle = handle
        if self._abort_requested and not handle.done():
            handle.cancel()
        try:
            return await handle
        finally:
            self._active_handle = None
            self._current_unit = ''

    def _finish(
        self,
        status: WorkflowStatus,
        *,
        exit_code: int,
        reason: str = '',
        max_iterations_reached: bool = False,
    ) -> TddWorkflowResult:
        self._status = status.value
        self._reason = reason
        return TddWorkflowResult(
            status=status.value,
            exit_code=exit_code,
            iterations=self._iteration,
            completed_entries=list(self._completed_entries),
            last_entry_id=self._current_entry,
            reason=reason,
            max_iterations_reached=max_iterations_reached,
        )

    def _check_control(self) -> TddWorkflowResult | None:
        if self._abort_requested:
            return self._finish(
                WorkflowStatus.ABORTED,
                exit_code=1,
                reason=self._abort_reason or 'aborted',
            )
        if self._stop_requested:
            return self._finish(
                WorkflowStatus.PAUSED,
                exit_code=PAUSE_EXIT_CODE,
                reason=self._stop_reason or 'stop requested',
            )
        return None

    @workflow.run
    async def run(self, inp: TddWorkflowInput) -> TddWorkflowResult:
        info = workflow.info()
        det_attempts = max(1, int(inp.deterministic_max_attempts))
        track_lifecycle = getattr(info, 'parent', None) is None and bool(inp.repo_root or inp.db_path)
        res: TddWorkflowResult | None = None
        err_reason = ''
        try:
            res = await self._run_inner(inp)
            return res
        except CancelledError as exc:
            err_reason = str(exc) or self._abort_reason or 'cancelled'
            raise
        except Exception as exc:
            err_reason = str(exc) or type(exc).__name__
            raise
        finally:
            if track_lifecycle:
                try:
                    st_val = (
                        res.status.lower()
                        if res is not None
                        else ('aborted' if self._abort_requested else 'failed')
                    )
                    reason = res.reason if res is not None else err_reason
                    code = int(res.exit_code) if res is not None else 1
                    await self._run_act(
                        ACT_WF_LIFECYCLE,
                        WorkflowLifecycleInput(
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            phase='exit',
                            workflow_type='tdd',
                            corpus=inp.corpus,
                            stage=inp.stage,
                            agent=inp.agent,
                            status=st_val,
                            reason=reason,
                            exit_code=code,
                            parent_workflow_id=inp.parent_workflow_id,
                        ),
                        dict,
                        start_to_close_s=60.0,
                        max_attempts=det_attempts,
                    )
                except BaseException:
                    pass

    async def _run_inner(self, inp: TddWorkflowInput) -> TddWorkflowResult:
        info = workflow.info()
        run_key = f'{info.workflow_id}:{info.run_id}'
        attempts_by_entry: dict[str, int] = {}
        retry_reasons_by_entry: dict[str, str] = {}
        consecutive_not_fixed_by_entry: dict[str, int] = {}
        review_rejects_by_entry: dict[str, int] = {}
        baseline_open_by_entry: dict[str, dict[str, list[Any]]] = {}
        sticky_entry_id = ''
        det_attempts = max(1, int(inp.deterministic_max_attempts))
        agent_timeout = float(inp.agent_timeout) if inp.agent_timeout > 0 else 7200.0
        verify_timeout = float(inp.verify_timeout) if inp.verify_timeout > 0 else 3600.0
        hb_timeout = float(inp.heartbeat_timeout) if inp.heartbeat_timeout > 0 else 300.0

        try:
            ctrl = self._check_control()
            if ctrl is not None:
                return ctrl

            if getattr(info, 'parent', None) is None and inp.repo_root:
                await self._run_act(
                    ACT_RECONCILE_CRASH,
                    {
                        'repo_root': inp.repo_root,
                        'db_path': inp.db_path,
                        'dry_run': inp.dry_run,
                    },
                    dict,
                    start_to_close_s=120.0,
                    max_attempts=det_attempts,
                )
            if getattr(info, 'parent', None) is None and (inp.repo_root or inp.db_path):
                await self._run_act(
                    ACT_WF_LIFECYCLE,
                    WorkflowLifecycleInput(
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        phase='enter',
                        workflow_type='tdd',
                        corpus=inp.corpus,
                        stage=inp.stage,
                        agent=inp.agent,
                        parent_workflow_id=inp.parent_workflow_id,
                    ),
                    dict,
                    start_to_close_s=60.0,
                    max_attempts=det_attempts,
                )
            ctrl = self._check_control()
            if ctrl is not None:
                return ctrl

            for iteration in range(1, max(1, int(inp.max_iterations)) + 1):
                # Clean-stop boundary #1: before u_tdd_select_entry
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                self._iteration = iteration

                # Unit 1: u_tdd_select_entry
                sel = await self._run_act(
                    ACT_TDD_SELECT_ENTRY,
                    TddSelectInput(
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        focus_entry_id=inp.focus_entry_id,
                        iteration=iteration,
                        run_key=run_key,
                        prefer_entry_id=sticky_entry_id,
                    ),
                    TddSelectResult,
                    start_to_close_s=120.0,
                    max_attempts=det_attempts,
                )
                if sel.outcome == 'abort':
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=1,
                        reason=sel.reason or 'todo select abort',
                    )
                if not sel.has_entry or sel.outcome == 'exit':
                    return self._finish(
                        WorkflowStatus.COMPLETED,
                        exit_code=0,
                        reason=sel.reason or 'no open entries',
                    )

                entry_id = sel.entry_id
                self._current_entry = entry_id
                if sel.baseline_open_captured and entry_id not in baseline_open_by_entry:
                    baseline_open_by_entry[entry_id] = dict(sel.baseline_open)
                attempt = attempts_by_entry.get(entry_id, int(inp.attempt_offset)) + 1
                attempts_by_entry[entry_id] = attempt

                # Clean-stop boundary #2: after u_tdd_select_entry, BEFORE launching agent
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # Unit 2: u_tdd_agent_fix (non-deterministic agent, maximum_attempts=1)
                if attempt == int(inp.attempt_offset) + 1:
                    eff_hint = inp.supervisor_hint
                else:
                    prev_reason = retry_reasons_by_entry.get(entry_id, '').strip()
                    eff_hint = (
                        f'上一轮验证失败原因：{prev_reason}。'
                        '请一并修复该问题/回归并确保目标测试与回归测试同时通过。'
                        if prev_reason else ''
                    )
                fix_res = await self._run_act(
                    ACT_TDD_AGENT_FIX,
                    TddFixInput(
                        repo_root=inp.repo_root,
                        entry_id=entry_id,
                        attempt=attempt,
                        head_before=sel.head_before,
                        db_path=inp.db_path,
                        agent=inp.agent,
                        dry_run=inp.dry_run,
                        agent_timeout=agent_timeout,
                        heartbeat_interval=inp.heartbeat_interval,
                        parent_workflow_id=inp.parent_workflow_id,
                        corpus=inp.corpus,
                        stage=inp.stage,
                        supervisor_hint=eff_hint,
                    ),
                    TddFixResult,
                    start_to_close_s=agent_timeout + 60.0,
                    heartbeat_timeout_s=hb_timeout,
                    max_attempts=1,
                )
                if fix_res.outcome == 'agent_failed':
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=AGENT_EXIT_CODE,
                        reason=fix_res.reason or 'agent_failed',
                    )
                if fix_res.outcome == 'exit':
                    return self._finish(
                        WorkflowStatus.COMPLETED,
                        exit_code=0,
                        reason=fix_res.reason or 'early exit',
                    )
                if fix_res.outcome == 'retry':
                    sticky_entry_id = entry_id
                    if fix_res.reason:
                        retry_reasons_by_entry[entry_id] = str(fix_res.reason).strip()
                    rep_files = (fix_res.report or {}).get('files_changed') if isinstance(fix_res.report, dict) else None
                    if fix_res.conclusion == 'not_fixed' and isinstance(rep_files, list) and not rep_files:
                        consecutive_not_fixed_by_entry[entry_id] = (
                            consecutive_not_fixed_by_entry.get(entry_id, 0) + 1
                        )
                        if consecutive_not_fixed_by_entry[entry_id] >= 2:
                            return self._finish(
                                WorkflowStatus.PAUSED,
                                exit_code=PAUSE_EXIT_CODE,
                                reason=(
                                    f'consecutive not_fixed for {entry_id}: '
                                    f'{fix_res.reason or "blocked outside src/"}'
                                ),
                            )
                    else:
                        consecutive_not_fixed_by_entry[entry_id] = 0
                    # Clean-stop boundary #3: after failed/reopened attempt
                    ctrl = self._check_control()
                    if ctrl is not None:
                        return ctrl
                    continue
                consecutive_not_fixed_by_entry[entry_id] = 0

                src_wh = fix_res.src_worktree_hash
                tests_wh = fix_res.tests_worktree_hash
                need_help_src_fixed = fix_res.need_help_src_fixed
                guard_head_before = fix_res.head_before or sel.head_before

                # Unit 3 (conditional): u_tdd_repair_test (agent, maximum_attempts=1)
                if fix_res.outcome == 'need_help' or fix_res.conclusion == 'need_help':
                    if not sel.repair_test_case_enabled:
                        return self._finish(
                            WorkflowStatus.PAUSED,
                            exit_code=PAUSE_EXIT_CODE,
                            reason=f'need_help for {entry_id} while flow.tdd.repair_test_case.enabled=false',
                        )
                    rep_res = await self._run_act(
                        ACT_TDD_REPAIR_TEST,
                        TddRepairInput(
                            repo_root=inp.repo_root,
                            entry_id=entry_id,
                            attempt=attempt,
                            need_help_src_fixed=need_help_src_fixed,
                            report=fix_res.report,
                            preexisting_dirty_tests=list(fix_res.preexisting_dirty_tests),
                            db_path=inp.db_path,
                            agent=inp.agent,
                            dry_run=inp.dry_run,
                            agent_timeout=agent_timeout,
                            heartbeat_interval=inp.heartbeat_interval,
                            parent_workflow_id=inp.parent_workflow_id,
                            corpus=inp.corpus,
                            stage=inp.stage,
                        ),
                        TddRepairResult,
                        start_to_close_s=agent_timeout + 60.0,
                        heartbeat_timeout_s=hb_timeout,
                        max_attempts=1,
                    )
                    if rep_res.outcome == 'agent_failed':
                        return self._finish(
                            WorkflowStatus.FAILED,
                            exit_code=AGENT_EXIT_CODE,
                            reason=rep_res.reason or 'repair agent failed',
                        )
                    if rep_res.outcome == 'exit':
                        return self._finish(
                            WorkflowStatus.COMPLETED,
                            exit_code=0,
                            reason=rep_res.reason or 'repair exit',
                        )
                    # Clean-stop boundary #4: after u_tdd_repair_test
                    ctrl = self._check_control()
                    if ctrl is not None:
                        return ctrl
                    if rep_res.outcome == 'retry':
                        sticky_entry_id = entry_id
                        if rep_res.reason:
                            retry_reasons_by_entry[entry_id] = str(rep_res.reason).strip()
                        continue
                    src_wh = rep_res.src_worktree_hash or src_wh
                    tests_wh = rep_res.tests_worktree_hash or tests_wh
                    guard_head_before = rep_res.head_after or guard_head_before
                    need_help_src_fixed = bool(rep_res.src_committed)

                # Unit 4: u_tdd_git_guard
                guard_res = await self._run_act(
                    ACT_TDD_GIT_GUARD,
                    TddGitGuardInput(
                        repo_root=inp.repo_root,
                        entry_id=entry_id,
                        attempt=attempt,
                        head_before=guard_head_before,
                        src_worktree_hash=src_wh,
                        verify_only=fix_res.verify_only,
                        need_help_src_fixed=need_help_src_fixed,
                        report=fix_res.report,
                        preexisting_dirty_tests=list(fix_res.preexisting_dirty_tests),
                        db_path=inp.db_path,
                        parent_workflow_id=inp.parent_workflow_id,
                        corpus=inp.corpus,
                        stage=inp.stage,
                    ),
                    TddGitGuardResult,
                    start_to_close_s=120.0,
                    max_attempts=det_attempts,
                )
                if guard_res.outcome == 'abort':
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=1,
                        reason=guard_res.reason or 'git guard abort',
                    )
                if guard_res.outcome == 'exit':
                    return self._finish(
                        WorkflowStatus.COMPLETED,
                        exit_code=0,
                        reason=guard_res.reason or 'git guard exit',
                    )
                if not guard_res.passed or guard_res.outcome == 'retry':
                    sticky_entry_id = entry_id
                    retry_reasons_by_entry[entry_id] = str(guard_res.reason or '').strip()
                    # Clean-stop boundary #3: after failed/reopened attempt
                    ctrl = self._check_control()
                    if ctrl is not None:
                        return ctrl
                    continue

                # Unit 5: u_tdd_targeted_verify
                tgt_res = await self._run_act(
                    ACT_TDD_TARGETED_VERIFY,
                    TddTargetedVerifyInput(
                        repo_root=inp.repo_root,
                        entry_id=entry_id,
                        entry_kind=sel.entry_kind,
                        test_name=sel.test_name or entry_id,
                        src_worktree_hash=src_wh,
                        tests_worktree_hash=tests_wh,
                        db_path=inp.db_path,
                        jobs=inp.jobs,
                        parent_workflow_id=inp.parent_workflow_id,
                        corpus=inp.corpus,
                        stage=inp.stage,
                    ),
                    TddVerifyResult,
                    start_to_close_s=verify_timeout,
                    heartbeat_timeout_s=hb_timeout,
                    max_attempts=det_attempts,
                )
                if not tgt_res.passed or tgt_res.outcome == 'retry':
                    sticky_entry_id = entry_id
                    retry_reasons_by_entry[entry_id] = str(tgt_res.reason or '').strip()
                    # Clean-stop boundary #3: after failed/reopened attempt
                    ctrl = self._check_control()
                    if ctrl is not None:
                        return ctrl
                    continue

                # Optional checkpoint Unit: u_tdd_code_review (refreshed per u_tdd_select_entry)
                if sel.codereview_enabled and not fix_res.verify_only and not inp.dry_run:
                    rev_res = await self._run_act(
                        ACT_TDD_CODE_REVIEW,
                        TddCodeReviewInput(
                            repo_root=inp.repo_root,
                            entry_id=entry_id,
                            attempt=attempt,
                            src_worktree_hash=src_wh,
                            report=fix_res.report,
                            agent=inp.agent,
                            db_path=inp.db_path,
                            dry_run=inp.dry_run,
                            agent_timeout=agent_timeout,
                            heartbeat_interval=inp.heartbeat_interval,
                            parent_workflow_id=inp.parent_workflow_id,
                            corpus=inp.corpus,
                            stage=inp.stage,
                        ),
                        TddCodeReviewResult,
                        start_to_close_s=agent_timeout + 60.0,
                        heartbeat_timeout_s=hb_timeout,
                        max_attempts=1,
                    )
                    if rev_res.outcome == 'agent_failed':
                        return self._finish(
                            WorkflowStatus.FAILED,
                            exit_code=AGENT_EXIT_CODE,
                            reason=rev_res.reason or 'codereview agent failed',
                        )
                    if not rev_res.approved or rev_res.outcome == 'retry':
                        reject_cnt = review_rejects_by_entry.get(entry_id, 0) + 1
                        review_rejects_by_entry[entry_id] = reject_cnt
                        ctrl = self._check_control()
                        if ctrl is not None:
                            return ctrl
                        if reject_cnt >= max(1, int(sel.codereview_max_rejects)):
                            return self._finish(
                                WorkflowStatus.FAILED,
                                exit_code=1,
                                reason=(
                                    f'codereview rejected {entry_id} '
                                    f'{reject_cnt} time(s): {rev_res.reason}'
                                ),
                            )
                        sticky_entry_id = entry_id
                        retry_reasons_by_entry[entry_id] = f'[codereview] {rev_res.reason}'.strip()
                        continue

                # Unit 6: u_tdd_full_regression
                completed_set = set(self._completed_entries)
                active_ignored = [
                    oid for oid in inp.ignored_open_ids
                    if oid not in completed_set and oid != entry_id
                ]
                full_res = await self._run_act(
                    ACT_TDD_FULL_REGRESSION,
                    TddFullRegInput(
                        repo_root=inp.repo_root,
                        entry_id=entry_id,
                        entry_kind=sel.entry_kind,
                        src_worktree_hash=src_wh,
                        tests_worktree_hash=tests_wh,
                        db_path=inp.db_path,
                        jobs=inp.jobs,
                        parent_workflow_id=inp.parent_workflow_id,
                        corpus=inp.corpus,
                        stage=inp.stage,
                        ignored_open_ids=active_ignored,
                        baseline_open=baseline_open_by_entry.get(entry_id),
                    ),
                    TddVerifyResult,
                    start_to_close_s=verify_timeout,
                    heartbeat_timeout_s=hb_timeout,
                    max_attempts=det_attempts,
                )
                if not full_res.passed or full_res.outcome == 'retry':
                    sticky_entry_id = entry_id
                    retry_reasons_by_entry[entry_id] = str(full_res.reason or '').strip()
                    # Clean-stop boundary #3: after failed/reopened attempt
                    ctrl = self._check_control()
                    if ctrl is not None:
                        return ctrl
                    continue

                # Unit 7: u_tdd_commit_src
                commit_res = await self._run_act(
                    ACT_TDD_COMMIT_SRC,
                    TddCommitInput(
                        repo_root=inp.repo_root,
                        entry_id=entry_id,
                        attempt=attempt,
                        report=fix_res.report,
                        verify_only=fix_res.verify_only,
                        need_help_src_fixed=need_help_src_fixed,
                        agent=inp.agent,
                        db_path=inp.db_path,
                        dry_run=inp.dry_run,
                        parent_workflow_id=inp.parent_workflow_id,
                        corpus=inp.corpus,
                        stage=inp.stage,
                        src_worktree_hash=src_wh,
                    ),
                    TddCommitResult,
                    start_to_close_s=300.0,
                    max_attempts=det_attempts,
                )
                if commit_res.marked_done:
                    sticky_entry_id = ''
                    retry_reasons_by_entry.pop(entry_id, None)
                    review_rejects_by_entry.pop(entry_id, None)
                    baseline_open_by_entry.pop(entry_id, None)
                    self._completed_entries.append(entry_id)
                else:
                    sticky_entry_id = entry_id
                    retry_reasons_by_entry[entry_id] = str(
                        commit_res.reason or 'git commit src/ failed (pre-commit rejected)'
                    ).strip()

                # Clean-stop boundary #5: after u_tdd_commit_src
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                if inp.focus_entry_id and commit_res.marked_done:
                    return self._finish(
                        WorkflowStatus.COMPLETED,
                        exit_code=0,
                        reason=f'focus entry {entry_id} completed',
                    )

            # Dead-loop fuse reached
            return self._finish(
                WorkflowStatus.COMPLETED,
                exit_code=0,
                reason=f'max_iterations ({inp.max_iterations}) reached',
                max_iterations_reached=True,
            )
        except (ActivityError, CancelledError):
            if self._abort_requested:
                return self._finish(
                    WorkflowStatus.ABORTED,
                    exit_code=1,
                    reason=self._abort_reason or 'aborted',
                )
            raise
