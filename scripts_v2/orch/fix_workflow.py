"""Temporal ``FixWorkflow`` — fine-grained 10-unit fix orchestration + ``TddWorkflow`` child (Plan §2.2B).

Strictly sandbox-safe: imports only stdlib, ``temporalio``, ``orch.signals``,
``orch.fix_types``, and ``orch.tdd_types``.  All I/O, git operations, SQLite
access, and agent invocations happen inside the 10 activities in
``orch.fix_activities`` and the ``TddWorkflow`` child workflow.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any, TypeVar

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, CancelledError, ChildWorkflowError

from .fix_types import (
    ACT_ET_AGENT,
    ACT_ET_CHECK_EXTRACTED,
    ACT_ET_COMMIT_GAP,
    ACT_ET_VERIFY_FAILS,
    ACT_ET_VERIFY_FORTRAN_SAFE,
    ACT_ET_VERIFY_STRUCTURE,
    ACT_ET_VERIFY_TDD,
    ACT_FIX_BEGIN,
    ACT_FIX_FINALIZE_STEM,
    ACT_RECONVERT_CANDIDATES,
    EtAgentInput,
    EtAgentResult,
    EtCheckExtractedInput,
    EtCheckExtractedResult,
    EtCommitGapInput,
    EtCommitGapResult,
    EtVerifyFailsInput,
    EtVerifyFortranSafeInput,
    EtVerifyResult,
    EtVerifyStructureInput,
    EtVerifyStructureResult,
    EtVerifyTddInput,
    EtVerifyTddResult,
    FixBeginInput,
    FixBeginResult,
    FixFinalizeStemInput,
    FixFinalizeStemResult,
    FixWorkflowInput,
    FixWorkflowResult,
    ReconvertCandidatesInput,
    ReconvertCandidatesResult,
)
from .signals import (
    ACT_WF_LIFECYCLE,
    AbortPayload,
    QUERY_STATUS,
    SIGNAL_ABORT,
    SIGNAL_REQUEST_STOP,
    StopPayload,
    WorkflowLifecycleInput,
    WorkflowStatus,
    stage_for_fail_status,
)
from .wf_ids import child_tdd_workflow_id
from .tdd_types import TddWorkflowInput, TddWorkflowResult

T = TypeVar('T')

AGENT_EXIT_CODE = 75
PAUSE_EXIT_CODE = 76


@workflow.defn(name='FixWorkflow')
class FixWorkflow:
    """Fine-grained 10-unit fix workflow with ``TddWorkflow`` child workflow."""

    def __init__(self) -> None:
        self._status: str = WorkflowStatus.RUNNING.value
        self._current_unit: str = ''
        self._verify_attempt: int = 0
        self._et_entry_id: str = ''
        self._child_workflow_id: str = ''
        self._reconverted: bool = False
        self._fix_outcome: str = ''
        self._reason: str = ''
        self._stop_requested: bool = False
        self._stop_reason: str = ''
        self._abort_requested: bool = False
        self._abort_reason: str = ''
        self._active_handle: workflow.ActivityHandle[Any] | None = None
        self._active_child: workflow.ChildWorkflowHandle[Any, Any] | None = None

    async def _forward_child_signal(
        self,
        child: workflow.ChildWorkflowHandle[Any, Any],
        signal_name: str,
        payload: Any,
    ) -> None:
        try:
            await child.signal(signal_name, payload)
        except Exception:
            # Child may already have completed/closed by the time signal arrives.
            pass

    @workflow.signal(name=SIGNAL_REQUEST_STOP)
    def request_stop(self, payload: StopPayload | None = None) -> None:
        """Cooperatively pause at the next clean unit boundary (forwarding to child)."""
        self._stop_requested = True
        self._stop_reason = payload.reason if payload else ''
        if self._active_child is not None and not self._active_child.done():
            asyncio.create_task(
                self._forward_child_signal(
                    self._active_child,
                    SIGNAL_REQUEST_STOP,
                    payload or StopPayload(reason=self._stop_reason),
                )
            )

    @workflow.signal(name=SIGNAL_ABORT)
    def abort(self, payload: AbortPayload | None = None) -> None:
        """Abort immediately and cancel any active activity or child workflow."""
        self._abort_requested = True
        self._abort_reason = payload.reason if payload else ''
        if self._active_handle is not None and not self._active_handle.done():
            self._active_handle.cancel()
        if self._active_child is not None and not self._active_child.done():
            asyncio.create_task(
                self._forward_child_signal(
                    self._active_child,
                    SIGNAL_ABORT,
                    payload or AbortPayload(reason=self._abort_reason),
                )
            )
            self._active_child.cancel()

    @workflow.query(name=QUERY_STATUS)
    def status(self) -> dict[str, Any]:
        """Return live workflow progress snapshot."""
        return {
            'status': self._status,
            'current_unit': self._current_unit,
            'verify_attempt': self._verify_attempt,
            'et_entry_id': self._et_entry_id,
            'child_workflow_id': self._child_workflow_id,
            'reconverted': self._reconverted,
            'fix_outcome': self._fix_outcome,
            'stop_requested': self._stop_requested,
            'abort_requested': self._abort_requested,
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
        fix_outcome: str,
        exit_code: int = 0,
        reason: str = '',
    ) -> FixWorkflowResult:
        self._status = status.value
        self._fix_outcome = fix_outcome
        self._reason = reason
        return FixWorkflowResult(
            status=status.value,
            fix_outcome=fix_outcome,
            et_entry_id=self._et_entry_id,
            reconverted=self._reconverted,
            reason=reason,
            exit_code=exit_code,
        )

    def _check_control(self) -> FixWorkflowResult | None:
        if self._abort_requested:
            return self._finish(
                WorkflowStatus.ABORTED,
                fix_outcome='aborted',
                exit_code=1,
                reason=self._abort_reason or 'aborted',
            )
        if self._stop_requested:
            return self._finish(
                WorkflowStatus.PAUSED,
                fix_outcome='paused',
                exit_code=PAUSE_EXIT_CODE,
                reason=self._stop_reason or 'stop requested',
            )
        return None

    @workflow.run
    async def run(self, inp: FixWorkflowInput) -> FixWorkflowResult:
        info = workflow.info()
        eff_stage = inp.stage or stage_for_fail_status(inp.fail_status)
        det_attempts = max(1, int(inp.deterministic_max_attempts))
        track_lifecycle = getattr(info, 'parent', None) is None and bool(inp.repo_root or inp.db_path)
        res: FixWorkflowResult | None = None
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
                            config_path=inp.config_path,
                            phase='exit',
                            workflow_type='fix',
                            corpus=inp.corpus,
                            stage=eff_stage,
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

    async def _run_inner(self, inp: FixWorkflowInput) -> FixWorkflowResult:
        info = workflow.info()
        eff_stage = inp.stage or stage_for_fail_status(inp.fail_status)
        det_attempts = max(1, int(inp.deterministic_max_attempts))
        agent_timeout = float(inp.agent_timeout) if inp.agent_timeout > 0 else 7200.0
        verify_timeout = float(inp.verify_timeout) if inp.verify_timeout > 0 else 3600.0
        hb_timeout = float(inp.heartbeat_timeout) if inp.heartbeat_timeout > 0 else 300.0

        if getattr(info, 'parent', None) is None and (inp.repo_root or inp.db_path):
            await self._run_act(
                ACT_WF_LIFECYCLE,
                WorkflowLifecycleInput(
                    repo_root=inp.repo_root,
                    db_path=inp.db_path,
                    config_path=inp.config_path,
                    phase='enter',
                    workflow_type='fix',
                    corpus=inp.corpus,
                    stage=eff_stage,
                    agent=inp.agent,
                    parent_workflow_id=inp.parent_workflow_id,
                ),
                dict,
                start_to_close_s=60.0,
                max_attempts=det_attempts,
            )

        try:
            # Clean-stop boundary #1: before u_fix_begin
            ctrl = self._check_control()
            if ctrl is not None:
                return ctrl

            # Unit 1: u_fix_begin (runs ONCE per fix cycle, outside extract_loop — C2/C3)
            begin_res = await self._run_act(
                ACT_FIX_BEGIN,
                FixBeginInput(
                    config_path=inp.config_path,
                    repo_root=inp.repo_root,
                    db_path=inp.db_path,
                    corpus=inp.corpus,
                    key=inp.key,
                    stem=inp.stem,
                    baseline=inp.baseline,
                    fail_status=inp.fail_status,
                    fail_details=inp.fail_details,
                    max_fix_attempts=inp.max_fix_attempts,
                    fix_round=inp.fix_round,
                    mode=inp.mode,
                    strategy=inp.strategy,
                    parent_workflow_id=inp.parent_workflow_id,
                    parent_unit_key=inp.parent_unit_key,
                    stage=eff_stage,
                ),
                FixBeginResult,
                start_to_close_s=120.0,
                max_attempts=det_attempts,
            )
            if begin_res.failure_stale and not begin_res.et_already_committed:
                return self._finish(
                    WorkflowStatus.COMPLETED, fix_outcome='stale',
                    exit_code=0, reason=begin_res.reason,
                )
            if begin_res.budget_exhausted:
                return self._finish(
                    WorkflowStatus.COMPLETED,
                    fix_outcome='giveup',
                    exit_code=0,
                    reason=begin_res.reason or 'max_fix_attempts exhausted',
                )

            eff_corpus = begin_res.corpus or inp.corpus

            # Clean-stop boundary #2: after u_fix_begin
            ctrl = self._check_control()
            if ctrl is not None:
                return ctrl

            et_done = False
            et_entry_id = ''
            et_entry_ids: list[str] = []

            if begin_res.et_already_committed:
                if begin_res.et_entry_id:
                    et_done = True
                    et_entry_id = begin_res.et_entry_id
                    et_entry_ids = list(begin_res.et_entry_ids or [et_entry_id])
                    self._et_entry_id = et_entry_id
                else:
                    # Crash-window recovery: git commit exists with ALForce-Unit trailer
                    # and u_reconcile_crash backfilled units, so u_et_commit_gap skips
                    # git commit and registers todo in Store.
                    commit_res = await self._run_act(
                        ACT_ET_COMMIT_GAP,
                        EtCommitGapInput(
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            corpus=eff_corpus,
                            key=inp.key,
                            stem=inp.stem,
                            fail_status=inp.fail_status,
                            agent=inp.agent,
                            fix_round=inp.fix_round,
                            et_tests={},
                            dry_run=inp.dry_run,
                            parent_workflow_id=inp.parent_workflow_id,
                            parent_unit_key=inp.parent_unit_key,
                            stage=eff_stage,
                        ),
                        EtCommitGapResult,
                        start_to_close_s=300.0,
                        max_attempts=det_attempts,
                    )
                    if commit_res.ok and commit_res.et_done:
                        et_done = True
                        et_entry_id = commit_res.et_entry_id
                        et_entry_ids = list(commit_res.et_entry_ids or ([et_entry_id] if et_entry_id else []))
                        self._et_entry_id = et_entry_id
                # Clean-stop boundary before launching TddWorkflow
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl
            else:
                # extract_loop: Units 2 -> 3 -> 4 -> 5 -> 6
                max_retries = max(1, int(inp.max_verify_retries))
                for verify_attempt in range(1, max_retries + 1):
                    ctrl = self._check_control()
                    if ctrl is not None:
                        return ctrl

                    self._verify_attempt = verify_attempt

                    # Unit 2: u_et_agent (non-deterministic agent, max_attempts=1)
                    agent_res = await self._run_act(
                        ACT_ET_AGENT,
                        EtAgentInput(
                            config_path=inp.config_path,
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            corpus=eff_corpus,
                            key=inp.key,
                            stem=inp.stem,
                            baseline=inp.baseline,
                            fail_summary=begin_res.fail_summary,
                            src_file=begin_res.src_file,
                            log_path=inp.log_path,
                            agent=inp.agent,
                            verify_attempt=verify_attempt,
                            fix_round=inp.fix_round,
                            head_before=begin_res.head_before,
                            dry_run=inp.dry_run,
                            agent_timeout=agent_timeout,
                            heartbeat_interval=inp.heartbeat_interval,
                            parent_workflow_id=inp.parent_workflow_id,
                            parent_unit_key=inp.parent_unit_key,
                            stage=eff_stage,
                            supervisor_hint=inp.supervisor_hint,
                        ),
                        EtAgentResult,
                        start_to_close_s=agent_timeout + 60.0,
                        heartbeat_timeout_s=hb_timeout,
                        max_attempts=1,
                    )
                    if agent_res.agent_failed:
                        return self._finish(
                            WorkflowStatus.FAILED,
                            fix_outcome='agent_failed',
                            exit_code=AGENT_EXIT_CODE,
                            reason=agent_res.reason or 'et_agent failed',
                        )
                    if not agent_res.ok:
                        ctrl = self._check_control()
                        if ctrl is not None:
                            return ctrl
                        continue

                    # Unit 3: u_et_verify_structure (HEAD guard + collect + structure)
                    struct_res = await self._run_act(
                        ACT_ET_VERIFY_STRUCTURE,
                        EtVerifyStructureInput(
                            fail_status=inp.fail_status,
                            baseline=inp.baseline,
                            config_path=inp.config_path,
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            corpus=eff_corpus,
                            key=inp.key,
                            stem=inp.stem,
                            head_before=agent_res.head_before or begin_res.head_before,
                            preexisting_untracked_tests=list(agent_res.preexisting_untracked_tests),
                            preexisting_dirty_src=list(agent_res.preexisting_dirty_src),
                            preexisting_dirty_tests=list(agent_res.preexisting_dirty_tests),
                            verify_attempt=verify_attempt,
                            fix_round=inp.fix_round,
                            parent_workflow_id=inp.parent_workflow_id,
                            parent_unit_key=inp.parent_unit_key,
                            stage=eff_stage,
                        ),
                        EtVerifyStructureResult,
                        start_to_close_s=300.0,
                        max_attempts=det_attempts,
                    )
                    if struct_res.failure_stale:
                        return self._finish(
                            WorkflowStatus.COMPLETED, fix_outcome='stale',
                            exit_code=0, reason=struct_res.reason,
                        )
                    if not struct_res.ok:
                        # Clean-stop boundary #3a: after failed verify (cleaned)
                        ctrl = self._check_control()
                        if ctrl is not None:
                            return ctrl
                        continue

                    # Unit 4: u_et_verify_fortran_safe
                    fsafe_res = await self._run_act(
                        ACT_ET_VERIFY_FORTRAN_SAFE,
                        EtVerifyFortranSafeInput(
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            corpus=eff_corpus,
                            key=inp.key,
                            verify_attempt=verify_attempt,
                            fix_round=inp.fix_round,
                            tests_worktree_hash=struct_res.tests_worktree_hash,
                            et_tests=struct_res.et_tests,
                            preexisting_untracked_tests=list(
                                struct_res.preexisting_untracked_tests
                                or agent_res.preexisting_untracked_tests
                            ),
                            parent_workflow_id=inp.parent_workflow_id,
                            parent_unit_key=inp.parent_unit_key,
                            stage=eff_stage,
                        ),
                        EtVerifyResult,
                        start_to_close_s=300.0,
                        max_attempts=det_attempts,
                    )
                    if not fsafe_res.ok:
                        # Clean-stop boundary #3b: after failed verify (cleaned)
                        ctrl = self._check_control()
                        if ctrl is not None:
                            return ctrl
                        continue

                    # Unit 5: u_et_verify_fails
                    fails_res = await self._run_act(
                        ACT_ET_VERIFY_FAILS,
                        EtVerifyFailsInput(
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            corpus=eff_corpus,
                            key=inp.key,
                            verify_attempt=verify_attempt,
                            fix_round=inp.fix_round,
                            tests_worktree_hash=struct_res.tests_worktree_hash,
                            et_tests=struct_res.et_tests,
                            preexisting_untracked_tests=list(
                                struct_res.preexisting_untracked_tests
                                or agent_res.preexisting_untracked_tests
                            ),
                            dry_run=inp.dry_run,
                            parent_workflow_id=inp.parent_workflow_id,
                            parent_unit_key=inp.parent_unit_key,
                            stage=eff_stage,
                        ),
                        EtVerifyResult,
                        start_to_close_s=verify_timeout,
                        heartbeat_timeout_s=hb_timeout,
                        max_attempts=det_attempts,
                    )
                    if not fails_res.ok:
                        # Clean-stop boundary #3c: after failed verify (cleaned)
                        ctrl = self._check_control()
                        if ctrl is not None:
                            return ctrl
                        continue

                    # Unit 6: u_et_commit_gap
                    commit_res = await self._run_act(
                        ACT_ET_COMMIT_GAP,
                        EtCommitGapInput(
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            corpus=eff_corpus,
                            key=inp.key,
                            stem=inp.stem,
                            fail_status=inp.fail_status,
                            agent=inp.agent,
                            fix_round=inp.fix_round,
                            et_tests=struct_res.et_tests,
                            preexisting_untracked_tests=list(
                                struct_res.preexisting_untracked_tests
                                or agent_res.preexisting_untracked_tests
                            ),
                            dry_run=inp.dry_run,
                            parent_workflow_id=inp.parent_workflow_id,
                            parent_unit_key=inp.parent_unit_key,
                            stage=eff_stage,
                        ),
                        EtCommitGapResult,
                        start_to_close_s=300.0,
                        max_attempts=det_attempts,
                    )
                    if commit_res.ok and commit_res.et_done:
                        et_done = True
                        et_entry_id = commit_res.et_entry_id
                        et_entry_ids = list(commit_res.et_entry_ids or ([et_entry_id] if et_entry_id else []))
                        self._et_entry_id = et_entry_id
                        # Clean-stop boundary #4: immediately after u_et_commit_gap,
                        # BEFORE launching TddWorkflow (resume skips extraction!)
                        ctrl = self._check_control()
                        if ctrl is not None:
                            return ctrl
                        break

                    ctrl = self._check_control()
                    if ctrl is not None:
                        return ctrl

            # Unit 7: u_et_check_extracted (when extract_loop exhausted without et_done)
            if not et_done:
                chk_res = await self._run_act(
                    ACT_ET_CHECK_EXTRACTED,
                    EtCheckExtractedInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=eff_corpus,
                        key=inp.key,
                        fail_status=inp.fail_status,
                        fix_round=inp.fix_round,
                        mode=inp.mode,
                        strategy=inp.strategy,
                        parent_workflow_id=inp.parent_workflow_id,
                        parent_unit_key=inp.parent_unit_key,
                        stage=eff_stage,
                    ),
                    EtCheckExtractedResult,
                    start_to_close_s=120.0,
                    max_attempts=det_attempts,
                )
                return self._finish(
                    WorkflowStatus.COMPLETED,
                    fix_outcome=chk_res.fix_outcome or 'giveup',
                    exit_code=0,
                    reason=chk_res.reason or 'extraction exhausted',
                )

            target_entries = et_entry_ids or ([et_entry_id] if et_entry_id else [])
            primary_entry = target_entries[0] if target_entries else et_entry_id
            if target_entries:
                self._et_entry_id = primary_entry
                # Child Workflow: TddWorkflow in drain-all mode (focus_entry_id='')
                # so extracted entries and any remaining/regression open todo entries
                # are all resolved before FixWorkflow exits.
                child_wf_id = child_tdd_workflow_id(
                    info.workflow_id,
                    corpus=eff_corpus,
                    entry_id=primary_entry,
                    fix_round=inp.fix_round,
                )
                self._child_workflow_id = child_wf_id
                self._current_unit = 'TddWorkflow'
                tdd_input = TddWorkflowInput(
                    repo_root=inp.repo_root,
                    db_path=inp.db_path,
                    agent=inp.agent,
                    max_iterations=inp.max_tdd_iterations,
                    focus_entry_id='',
                    dry_run=inp.dry_run,
                    jobs=inp.jobs,
                    verify_timeout=verify_timeout,
                    agent_timeout=agent_timeout,
                    heartbeat_interval=inp.heartbeat_interval,
                    heartbeat_timeout=hb_timeout,
                    deterministic_max_attempts=det_attempts,
                    parent_workflow_id=info.workflow_id,
                    corpus=eff_corpus,
                    stage=eff_stage,
                    ignored_open_ids=list(target_entries),
                )
                child_handle = await workflow.start_child_workflow(
                    'TddWorkflow',
                    tdd_input,
                    id=child_wf_id,
                    result_type=TddWorkflowResult,
                    cancellation_type=workflow.ChildWorkflowCancellationType.WAIT_CANCELLATION_COMPLETED,
                )
                self._active_child = child_handle
                if self._abort_requested and not child_handle.done():
                    asyncio.create_task(
                        self._forward_child_signal(
                            child_handle,
                            SIGNAL_ABORT,
                            AbortPayload(reason=self._abort_reason),
                        )
                    )
                    child_handle.cancel()
                elif self._stop_requested and not child_handle.done():
                    asyncio.create_task(
                        self._forward_child_signal(
                            child_handle,
                            SIGNAL_REQUEST_STOP,
                            StopPayload(reason=self._stop_reason),
                        )
                    )

                try:
                    tdd_res = await child_handle
                finally:
                    self._active_child = None
                    self._current_unit = ''

                if tdd_res.status == WorkflowStatus.ABORTED.value or self._abort_requested:
                    return self._finish(
                        WorkflowStatus.ABORTED,
                        fix_outcome='aborted',
                        exit_code=1,
                        reason=tdd_res.reason or self._abort_reason or 'child TddWorkflow aborted',
                    )
                # Clean-stop boundary #5: after TddWorkflow completes/pauses
                if tdd_res.status == WorkflowStatus.PAUSED.value or self._stop_requested:
                    return self._finish(
                        WorkflowStatus.PAUSED,
                        fix_outcome='paused',
                        exit_code=PAUSE_EXIT_CODE,
                        reason=tdd_res.reason or self._stop_reason or 'paused after TddWorkflow',
                    )
                if tdd_res.exit_code == AGENT_EXIT_CODE:
                    return self._finish(
                        WorkflowStatus.FAILED,
                        fix_outcome='agent_failed',
                        exit_code=AGENT_EXIT_CODE,
                        reason=tdd_res.reason or 'child TddWorkflow agent failed',
                    )
                if tdd_res.status == WorkflowStatus.FAILED.value or tdd_res.exit_code != 0:
                    return self._finish(
                        WorkflowStatus.COMPLETED,
                        fix_outcome='retry',
                        exit_code=0,
                        reason=tdd_res.reason or f'child TddWorkflow exited {tdd_res.exit_code}',
                    )

                # Unit 8: u_et_verify_tdd
                vtdd_res = await self._run_act(
                    ACT_ET_VERIFY_TDD,
                    EtVerifyTddInput(
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=eff_corpus,
                        key=inp.key,
                        et_entry_id=primary_entry,
                        et_entry_ids=list(target_entries),
                        fix_round=inp.fix_round,
                        parent_workflow_id=inp.parent_workflow_id,
                        parent_unit_key=inp.parent_unit_key,
                        stage=eff_stage,
                    ),
                    EtVerifyTddResult,
                    start_to_close_s=120.0,
                    max_attempts=det_attempts,
                )
                # Clean-stop boundary #6: after u_et_verify_tdd
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl
                if not vtdd_res.ok:
                    return self._finish(
                        WorkflowStatus.COMPLETED,
                        fix_outcome=vtdd_res.fix_outcome or 'retry',
                        exit_code=0,
                        reason=vtdd_res.reason or 'et_verify_tdd failed',
                    )

            self._et_entry_id = primary_entry

            # Unit 9: u_reconvert_candidates
            reconv_res = await self._run_act(
                ACT_RECONVERT_CANDIDATES,
                ReconvertCandidatesInput(
                    config_path=inp.config_path,
                    repo_root=inp.repo_root,
                    db_path=inp.db_path,
                    corpus=eff_corpus,
                    src_before_hash=begin_res.src_before_hash,
                    mode=inp.mode,
                    strategy=inp.strategy,
                    dry_run=inp.dry_run,
                    parent_workflow_id=inp.parent_workflow_id,
                    parent_unit_key=inp.parent_unit_key,
                    stage=eff_stage,
                ),
                ReconvertCandidatesResult,
                start_to_close_s=verify_timeout,
                heartbeat_timeout_s=hb_timeout,
                max_attempts=det_attempts,
            )
            self._reconverted = bool(reconv_res.reconverted)

            # Clean-stop boundary #7: after u_reconvert_candidates
            ctrl = self._check_control()
            if ctrl is not None:
                return ctrl

            # Unit 10: u_fix_finalize_stem
            fin_res = await self._run_act(
                ACT_FIX_FINALIZE_STEM,
                FixFinalizeStemInput(
                    config_path=inp.config_path,
                    repo_root=inp.repo_root,
                    db_path=inp.db_path,
                    corpus=eff_corpus,
                    key=inp.key,
                    fail_status=inp.fail_status,
                    fix_round=inp.fix_round,
                    mode=inp.mode,
                    strategy=inp.strategy,
                    parent_workflow_id=inp.parent_workflow_id,
                    parent_unit_key=inp.parent_unit_key,
                    stage=eff_stage,
                ),
                FixFinalizeStemResult,
                start_to_close_s=120.0,
                max_attempts=det_attempts,
            )
            return self._finish(
                WorkflowStatus.COMPLETED,
                fix_outcome=fin_res.fix_outcome or 'done',
                exit_code=0,
                reason=fin_res.reason,
            )
        except (ActivityError, ChildWorkflowError, CancelledError):
            if self._abort_requested:
                return self._finish(
                    WorkflowStatus.ABORTED,
                    fix_outcome='aborted',
                    exit_code=1,
                    reason=self._abort_reason or 'aborted',
                )
            raise
