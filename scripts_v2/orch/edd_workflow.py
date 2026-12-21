"""Temporal ``EddWorkflow`` — fine-grained 16-unit EDD orchestration + ``FixWorkflow`` child (Plan §2.2C).

Strictly sandbox-safe: imports only stdlib, ``temporalio``, ``orch.signals``,
``orch.edd_types``, and ``orch.fix_types``.  All I/O, git operations, SQLite
access, builds, benchmarks, and agent invocations happen inside activities in
``orch.edd_activities`` and the ``FixWorkflow`` child workflow.

Calls ``workflow.continue_as_new(next_input)`` after baseline and after each
completed stem so Temporal history stays strictly bounded even on 3,000+ stem
corpora.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any, TypeVar

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, CancelledError, ChildWorkflowError

from .edd_types import (
    ACT_BASELINE_BENCH_APPLY,
    ACT_BASELINE_BUILD,
    ACT_CONVERT_CANDIDATES,
    ACT_EDD_ENSURE_ORIGIN,
    ACT_EDD_LOAD_STATE,
    ACT_EDD_PREFLIGHT,
    ACT_EDD_RESOLVE_PLAN,
    ACT_EDD_SUMMARY,
    ACT_F2C_CHECK_FATAL,
    ACT_F2C_SCAN_PENDING,
    ACT_RECONCILE_CRASH,
    ACT_STEM_APPLY_PASS,
    ACT_STEM_BENCH_CLASSIFY,
    ACT_STEM_BUILD,
    ACT_STEM_FINALIZE_FAIL,
    ACT_STEM_RECORD_FAIL,
    ACT_STEM_SELECT_SETUP,
    ACT_SWEEP_BENCH_ALL_CPP,
    ACT_SWEEP_BUILD_ALL_CPP,
    BaselineBenchApplyInput,
    BaselineBenchApplyResult,
    BaselineBuildInput,
    BaselineBuildResult,
    ConvertCandidatesInput,
    ConvertCandidatesResult,
    EddEnsureOriginInput,
    EddEnsureOriginResult,
    EddLoadStateInput,
    EddLoadStateResult,
    EddPreflightInput,
    EddPreflightResult,
    EddResolvePlanInput,
    EddResolvePlanResult,
    EddSummaryInput,
    EddSummaryResult,
    EddWorkflowInput,
    EddWorkflowResult,
    F2cCheckFatalInput,
    F2cCheckFatalResult,
    F2cScanPendingInput,
    F2cScanPendingResult,
    StemApplyPassInput,
    StemApplyPassResult,
    StemBenchClassifyInput,
    StemBenchClassifyResult,
    StemBuildInput,
    StemBuildResult,
    StemFinalizeFailInput,
    StemFinalizeFailResult,
    StemRecordFailInput,
    StemRecordFailResult,
    StemSelectSetupInput,
    StemSelectSetupResult,
    SweepBenchInput,
    SweepBenchResult,
    SweepBuildInput,
    SweepBuildResult,
)
from .bisect_types import BisectWorkflowInput, BisectWorkflowResult
from .fix_types import FixWorkflowInput, FixWorkflowResult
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
from .wf_ids import child_bisect_workflow_id, child_fix_workflow_id

T = TypeVar('T')

AGENT_EXIT_CODE = 75
PAUSE_EXIT_CODE = 76
BASELINE_KEY = 'baseline/baseline'


@workflow.defn(name='EddWorkflow')
class EddWorkflow:
    """Fine-grained 16-unit EDD workflow with ``FixWorkflow`` child and ``continue_as_new``."""

    def __init__(self) -> None:
        self._status: str = WorkflowStatus.RUNNING.value
        self._current_unit: str = ''
        self._current_key: str = ''
        self._n_processed: int = 0
        self._is_baseline: bool = False
        self._continue_count: int = 0
        self._child_workflow_id: str = ''
        self._reason: str = ''
        self._stop_requested: bool = False
        self._stop_reason: str = ''
        self._abort_requested: bool = False
        self._abort_reason: str = ''
        self._active_handle: workflow.ActivityHandle[Any] | None = None
        self._active_child: workflow.ChildWorkflowHandle[Any, Any] | None = None
        self._current_stage: str = 'setup'
        self._continued: bool = False

    async def _forward_child_signal(
        self,
        child: workflow.ChildWorkflowHandle[Any, Any],
        signal_name: str,
        payload: Any,
    ) -> None:
        try:
            await child.signal(signal_name, payload)
        except Exception:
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
        """Return live EDD workflow progress snapshot."""
        return {
            'status': self._status,
            'current_unit': self._current_unit,
            'current_key': self._current_key,
            'n_processed': self._n_processed,
            'is_baseline': self._is_baseline,
            'continue_count': self._continue_count,
            'child_workflow_id': self._child_workflow_id,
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

    async def _run_fix_child(
        self,
        inp: EddWorkflowInput,
        *,
        corpus: str,
        phase: str,
        key: str,
        stem: str,
        baseline: bool,
        fail_status: str,
        fail_details: str,
        log_path: str,
        fix_round: int,
        max_fix_attempts: int,
        parent_unit_key: str = '',
    ) -> FixWorkflowResult:
        info = workflow.info()
        eff_stage = stage_for_fail_status(fail_status, phase=phase)
        child_wf_id = child_fix_workflow_id(
            info.workflow_id,
            corpus=corpus,
            phase=eff_stage or phase,
            stem_or_key=stem or key,
            fix_round=fix_round,
            continue_count=inp.continue_count,
        )
        self._child_workflow_id = child_wf_id
        self._current_unit = 'FixWorkflow'
        fix_input = FixWorkflowInput(
            config_path=inp.config_path,
            repo_root=inp.repo_root,
            db_path=inp.db_path,
            corpus=corpus,
            key=key,
            stem=stem,
            baseline=baseline,
            fail_status=fail_status,
            fail_details=fail_details,
            log_path=log_path,
            agent=inp.agent,
            mode=inp.mode,
            strategy=inp.strategy,
            max_verify_retries=inp.max_verify_retries,
            max_fix_attempts=max_fix_attempts,
            max_tdd_iterations=inp.max_tdd_iterations,
            fix_round=fix_round,
            dry_run=inp.dry_run,
            jobs=inp.jobs,
            verify_timeout=inp.verify_timeout,
            agent_timeout=inp.agent_timeout,
            heartbeat_interval=inp.heartbeat_interval,
            heartbeat_timeout=inp.heartbeat_timeout,
            deterministic_max_attempts=inp.deterministic_max_attempts,
            parent_workflow_id=info.workflow_id,
            parent_unit_key=parent_unit_key,
            stage=eff_stage,
        )
        child_handle = await workflow.start_child_workflow(
            'FixWorkflow',
            fix_input,
            id=child_wf_id,
            result_type=FixWorkflowResult,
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
            return await child_handle
        finally:
            self._active_child = None
            self._current_unit = ''

    async def _run_bisect_child(
        self,
        inp: EddWorkflowInput,
        *,
        corpus: str,
    ) -> BisectWorkflowResult:
        info = workflow.info()
        child_wf_id = child_bisect_workflow_id(
            info.workflow_id,
            corpus=corpus,
            fix=inp.fix,
        )
        self._child_workflow_id = child_wf_id
        self._current_unit = 'BisectWorkflow'
        bisect_input = BisectWorkflowInput(
            config_path=inp.config_path,
            repo_root=inp.repo_root,
            db_path=inp.db_path,
            corpus=corpus,
            mode=inp.mode,
            agent=inp.agent,
            fix=inp.fix,
            resume=(inp.action == 'resume'),
            all_cpp=True,
            batch_size=max(1, int(inp.bisect_batches)),
            dry_run=inp.dry_run,
            jobs=inp.jobs,
            strategy=inp.strategy,
            max_verify_retries=inp.max_verify_retries,
            max_fix_attempts=inp.max_fix_attempts,
            max_tdd_iterations=inp.max_tdd_iterations,
            build_timeout=inp.build_timeout,
            bench_timeout=inp.bench_timeout,
            agent_timeout=inp.agent_timeout,
            heartbeat_interval=inp.heartbeat_interval,
            heartbeat_timeout=inp.heartbeat_timeout,
            deterministic_max_attempts=inp.deterministic_max_attempts,
            parent_workflow_id=info.workflow_id,
            embedded_in_edd=True,
        )
        child_handle = await workflow.start_child_workflow(
            'BisectWorkflow',
            bisect_input,
            id=child_wf_id,
            result_type=BisectWorkflowResult,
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
            return await child_handle
        finally:
            self._active_child = None
            self._current_unit = ''

    def _finish(
        self,
        status: WorkflowStatus,
        *,
        exit_code: int = 0,
        reason: str = '',
    ) -> EddWorkflowResult:
        self._status = status.value
        self._reason = reason
        return EddWorkflowResult(
            status=status.value,
            exit_code=exit_code,
            n_processed=self._n_processed,
            reason=reason,
        )

    def _check_control(self) -> EddWorkflowResult | None:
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

    def _check_fix_child_terminal(
        self, fix_res: FixWorkflowResult
    ) -> EddWorkflowResult | None:
        if fix_res.status == WorkflowStatus.ABORTED.value or self._abort_requested:
            return self._finish(
                WorkflowStatus.ABORTED,
                exit_code=1,
                reason=fix_res.reason or self._abort_reason or 'child FixWorkflow aborted',
            )
        if fix_res.status == WorkflowStatus.PAUSED.value or self._stop_requested:
            return self._finish(
                WorkflowStatus.PAUSED,
                exit_code=PAUSE_EXIT_CODE,
                reason=fix_res.reason or self._stop_reason or 'paused during FixWorkflow',
            )
        if (
            fix_res.exit_code == AGENT_EXIT_CODE
            or fix_res.fix_outcome == 'agent_failed'
        ):
            return self._finish(
                WorkflowStatus.FAILED,
                exit_code=AGENT_EXIT_CODE,
                reason=fix_res.reason or 'child FixWorkflow agent failed',
            )
        return None

    def _next_continue_input(
        self,
        inp: EddWorkflowInput,
        *,
        corpus: str,
        is_baseline: bool,
        n_processed: int,
        fix_round_by_key: dict[str, int],
    ) -> EddWorkflowInput:
        return EddWorkflowInput(
            config_path=inp.config_path,
            repo_root=inp.repo_root,
            db_path=inp.db_path,
            corpus=corpus,
            action='resume',
            mode=inp.mode,
            agent=inp.agent,
            strategy=inp.strategy,
            fix=inp.fix,
            keep_going=inp.keep_going,
            advance=inp.advance,
            fresh=False,
            dry_run=inp.dry_run,
            sweep_benchmark=inp.sweep_benchmark,
            runtime_mode=inp.runtime_mode,
            bisect_batches=inp.bisect_batches,
            jobs=inp.jobs,
            max_verify_retries=inp.max_verify_retries,
            max_fix_attempts=inp.max_fix_attempts,
            max_tdd_iterations=inp.max_tdd_iterations,
            build_timeout=inp.build_timeout,
            bench_timeout=inp.bench_timeout,
            verify_timeout=inp.verify_timeout,
            agent_timeout=inp.agent_timeout,
            heartbeat_interval=inp.heartbeat_interval,
            heartbeat_timeout=inp.heartbeat_timeout,
            deterministic_max_attempts=inp.deterministic_max_attempts,
            setup_done=True,
            n_processed=n_processed,
            fix_round_by_key=dict(fix_round_by_key),
            is_baseline=is_baseline,
            continue_count=inp.continue_count + 1,
        )

    async def _run_summary(
        self,
        inp: EddWorkflowInput,
        corpus: str,
        det_attempts: int,
    ) -> None:
        await self._run_act(
            ACT_EDD_SUMMARY,
            EddSummaryInput(
                config_path=inp.config_path,
                repo_root=inp.repo_root,
                db_path=inp.db_path,
                corpus=corpus,
                mode=inp.mode,
                strategy=inp.strategy,
                dry_run=inp.dry_run,
            ),
            EddSummaryResult,
            start_to_close_s=120.0,
            max_attempts=det_attempts,
        )

    @workflow.run
    async def run(self, inp: EddWorkflowInput) -> EddWorkflowResult:
        info = workflow.info()
        det_attempts = max(1, int(inp.deterministic_max_attempts))
        track_lifecycle = getattr(info, 'parent', None) is None and bool(inp.repo_root or inp.db_path)
        self._current_stage = (
            'runtime' if (inp.setup_done and not inp.is_baseline) else (
                'build' if inp.setup_done else 'setup'
            )
        )
        self._continued = False
        res: EddWorkflowResult | None = None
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
            if track_lifecycle and not self._continued:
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
                            workflow_type='edd',
                            corpus=inp.corpus,
                            stage=self._current_stage,
                            action=inp.action,
                            agent=inp.agent,
                            status=st_val,
                            reason=reason,
                            exit_code=code,
                        ),
                        dict,
                        start_to_close_s=60.0,
                        max_attempts=det_attempts,
                    )
                except BaseException:
                    pass

    async def _run_inner(self, inp: EddWorkflowInput) -> EddWorkflowResult:
        det_attempts = max(1, int(inp.deterministic_max_attempts))
        build_timeout = float(inp.build_timeout) if inp.build_timeout > 0 else 3600.0
        bench_timeout = float(inp.bench_timeout) if inp.bench_timeout > 0 else 1800.0
        hb_timeout = float(inp.heartbeat_timeout) if inp.heartbeat_timeout > 0 else 300.0

        self._n_processed = int(inp.n_processed)
        self._is_baseline = bool(inp.is_baseline)
        self._continue_count = int(inp.continue_count)
        corpus = inp.corpus
        fix_round_by_key: dict[str, int] = dict(inp.fix_round_by_key)

        try:
            conv_unit_key = ''
            # ── Fresh start: crash reconcile + Setup + Phase ① + Phase ② + Load state
            if not inp.setup_done:
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                if inp.repo_root:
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
                if getattr(workflow.info(), 'parent', None) is None and (inp.repo_root or inp.db_path):
                    await self._run_act(
                        ACT_WF_LIFECYCLE,
                        WorkflowLifecycleInput(
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            config_path=inp.config_path,
                            phase='enter',
                            workflow_type='edd',
                            corpus=corpus,
                            stage='setup',
                            action=inp.action,
                            agent=inp.agent,
                        ),
                        dict,
                        start_to_close_s=60.0,
                        max_attempts=det_attempts,
                    )
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # Unit 1: u_edd_preflight
                pre_res = await self._run_act(
                    ACT_EDD_PREFLIGHT,
                    EddPreflightInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=corpus,
                        mode=inp.mode,
                        strategy=inp.strategy,
                        fix=inp.fix,
                        fresh=inp.fresh,
                        dry_run=inp.dry_run,
                    ),
                    EddPreflightResult,
                    start_to_close_s=300.0,
                    max_attempts=det_attempts,
                )
                if pre_res.corpus:
                    corpus = pre_res.corpus
                if not pre_res.ok:
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=1,
                        reason=pre_res.reason or 'preflight failed',
                    )
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # Unit 2: u_edd_ensure_origin
                orig_res = await self._run_act(
                    ACT_EDD_ENSURE_ORIGIN,
                    EddEnsureOriginInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=corpus,
                        mode=inp.mode,
                        strategy=inp.strategy,
                        jobs=inp.jobs,
                        bench_timeout=bench_timeout,
                        dry_run=inp.dry_run,
                    ),
                    EddEnsureOriginResult,
                    start_to_close_s=build_timeout + bench_timeout,
                    heartbeat_timeout_s=hb_timeout,
                    max_attempts=det_attempts,
                )
                if not orig_res.ok:
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=1,
                        reason=orig_res.reason or 'ensure_origin failed',
                    )
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # Unit 3: u_edd_resolve_plan
                plan_res = await self._run_act(
                    ACT_EDD_RESOLVE_PLAN,
                    EddResolvePlanInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=corpus,
                        mode=inp.mode,
                        strategy=inp.strategy,
                    ),
                    EddResolvePlanResult,
                    start_to_close_s=120.0,
                    max_attempts=det_attempts,
                )
                if not plan_res.ok:
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=1,
                        reason=plan_res.reason or 'resolve_plan failed',
                    )
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # Unit 4: u_convert_candidates
                self._current_stage = 'convert'
                conv_res = await self._run_act(
                    ACT_CONVERT_CANDIDATES,
                    ConvertCandidatesInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=corpus,
                        action=inp.action,
                        mode=inp.mode,
                        strategy=inp.strategy,
                        jobs=inp.jobs,
                        dry_run=inp.dry_run,
                    ),
                    ConvertCandidatesResult,
                    start_to_close_s=build_timeout,
                    heartbeat_timeout_s=hb_timeout,
                    max_attempts=det_attempts,
                )
                if not conv_res.ok:
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=1,
                        reason=conv_res.reason or 'convert_candidates failed',
                    )
                conv_unit_key = conv_res.unit_key
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # ── Phase ①: F2C_FAIL repair (when --fix) ────────────────
                if inp.fix:
                    prev_pending_keys: set[str] | None = None
                    prev_made_progress = False
                    while True:
                        ctrl = self._check_control()
                        if ctrl is not None:
                            return ctrl

                        # Unit 5: u_f2c_scan_pending
                        scan_res = await self._run_act(
                            ACT_F2C_SCAN_PENDING,
                            F2cScanPendingInput(
                                config_path=inp.config_path,
                                repo_root=inp.repo_root,
                                db_path=inp.db_path,
                                corpus=corpus,
                                mode=inp.mode,
                                strategy=inp.strategy,
                                max_fix_attempts=inp.max_fix_attempts,
                            ),
                            F2cScanPendingResult,
                            start_to_close_s=120.0,
                            max_attempts=det_attempts,
                        )
                        if not scan_res.enabled or not scan_res.pending:
                            break
                        cur_keys = {item.key for item in scan_res.pending}
                        if (
                            prev_pending_keys is not None
                            and cur_keys == prev_pending_keys
                            and not prev_made_progress
                        ):
                            break
                        prev_pending_keys = cur_keys

                        made_progress = False
                        for item in scan_res.pending:
                            ctrl = self._check_control()
                            if ctrl is not None:
                                return ctrl
                            rnd = max(
                                fix_round_by_key.get(item.key, 0) + 1,
                                int(getattr(item, 'next_fix_round', 0) or 0),
                            )
                            fix_round_by_key[item.key] = rnd
                            fix_res = await self._run_fix_child(
                                inp,
                                corpus=corpus,
                                phase='f2c',
                                key=item.key,
                                stem=item.stem,
                                baseline=False,
                                fail_status='F2C_FAIL',
                                fail_details=item.fail_details,
                                log_path=item.log_path,
                                fix_round=rnd,
                                max_fix_attempts=inp.max_fix_attempts,
                                parent_unit_key=conv_unit_key,
                            )
                            term = self._check_fix_child_terminal(fix_res)
                            if term is not None:
                                return term
                            if fix_res.fix_outcome == 'stale':
                                # Rescan without treating an unchanged queue as progress.
                                break
                            if fix_res.reconverted or fix_res.fix_outcome == 'done':
                                made_progress = True
                                break
                        prev_made_progress = made_progress

                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # Unit 6: u_f2c_check_fatal (always runs, even without --fix)
                fatal_res = await self._run_act(
                    ACT_F2C_CHECK_FATAL,
                    F2cCheckFatalInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=corpus,
                        mode=inp.mode,
                        strategy=inp.strategy,
                        dry_run=inp.dry_run,
                    ),
                    F2cCheckFatalResult,
                    start_to_close_s=120.0,
                    max_attempts=det_attempts,
                )
                if not fatal_res.ok:
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=1,
                        reason=fatal_res.reason or 'unconverted F2C_FAIL stems remain',
                    )
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # ── Phase ②: BUILD_FAIL sweep (when --fix, C8 in-memory) ─
                self._current_stage = 'build'
                if inp.fix:
                    prev_sweep_sig = ''
                    sweep_round = 0
                    sweep_build_ok = True
                    sweep_fail_reason = ''
                    while True:
                        ctrl = self._check_control()
                        if ctrl is not None:
                            return ctrl

                        sweep_round += 1
                        # Unit 7: u_sweep_build_all_cpp
                        sb_res = await self._run_act(
                            ACT_SWEEP_BUILD_ALL_CPP,
                            SweepBuildInput(
                                config_path=inp.config_path,
                                repo_root=inp.repo_root,
                                db_path=inp.db_path,
                                corpus=corpus,
                                mode=inp.mode,
                                strategy=inp.strategy,
                                jobs=inp.jobs,
                                round_no=sweep_round,
                                dry_run=inp.dry_run,
                            ),
                            SweepBuildResult,
                            start_to_close_s=build_timeout,
                            heartbeat_timeout_s=hb_timeout,
                            max_attempts=det_attempts,
                        )
                        if not sb_res.enabled or sb_res.empty:
                            sweep_build_ok = True
                            break

                        if sb_res.build_ok:
                            sweep_build_ok = True
                            eff_sweep_benchmark = (
                                sb_res.sweep_benchmark
                                if sb_res.sweep_benchmark is not None
                                else inp.sweep_benchmark
                            )
                            if not eff_sweep_benchmark:
                                break
                            ctrl = self._check_control()
                            if ctrl is not None:
                                return ctrl
                            # Unit 8: u_sweep_bench_all_cpp
                            self._current_stage = 'runtime'
                            sbench_res = await self._run_act(
                                ACT_SWEEP_BENCH_ALL_CPP,
                                SweepBenchInput(
                                    config_path=inp.config_path,
                                    repo_root=inp.repo_root,
                                    db_path=inp.db_path,
                                    corpus=corpus,
                                    mode=inp.mode,
                                    strategy=inp.strategy,
                                    bench_timeout=bench_timeout,
                                    round_no=sweep_round,
                                    dry_run=inp.dry_run,
                                ),
                                SweepBenchResult,
                                start_to_close_s=bench_timeout + 60.0,
                                heartbeat_timeout_s=hb_timeout,
                                max_attempts=det_attempts,
                            )
                            if sbench_res.bench_ok:
                                break
                            sweep_fail_status = sbench_res.fail_status or 'DIFF'
                            sweep_fail_details = sbench_res.fail_details
                            sweep_sig = sbench_res.failure_sig
                            sweep_log_path = sbench_res.log_path or sb_res.log_path
                            sweep_parent_unit_key = sbench_res.unit_key
                        else:
                            sweep_build_ok = False
                            sweep_fail_status = sb_res.fail_status or 'BUILD_FAIL'
                            sweep_fail_details = sb_res.fail_details
                            sweep_sig = sb_res.failure_sig
                            sweep_log_path = sb_res.log_path
                            sweep_parent_unit_key = sb_res.unit_key
                            sweep_fail_reason = (
                                f'all-C++ build failed ({sweep_fail_status}): '
                                f'{(sweep_fail_details or "unknown error")[:240]}'
                            )

                        if sweep_sig and sweep_sig == prev_sweep_sig:
                            if not sweep_build_ok:
                                sweep_fail_reason = (
                                    f'all-C++ build failed repeatedly with identical signature '
                                    f'({sweep_fail_status}): {(sweep_fail_details or "unknown error")[:240]}'
                                )
                            break
                        prev_sweep_sig = sweep_sig

                        ctrl = self._check_control()
                        if ctrl is not None:
                            return ctrl

                        sweep_fix_round = max(
                            sweep_round,
                            int(getattr(sb_res, 'next_fix_round', 0) or 0),
                        )
                        fix_res = await self._run_fix_child(
                            inp,
                            corpus=corpus,
                            phase='sweep',
                            key=BASELINE_KEY,
                            stem='baseline',
                            baseline=True,
                            fail_status=sweep_fail_status,
                            fail_details=sweep_fail_details,
                            log_path=sweep_log_path,
                            fix_round=sweep_fix_round,
                            max_fix_attempts=max(inp.max_fix_attempts, sweep_fix_round + 1),
                            parent_unit_key=sweep_parent_unit_key,
                        )
                        term = self._check_fix_child_terminal(fix_res)
                        if term is not None:
                            return term
                        if fix_res.fix_outcome == 'giveup':
                            if not sweep_build_ok and fix_res.reason:
                                sweep_fail_reason = (
                                    f'all-C++ build failed ({sweep_fail_status}) '
                                    f'and baseline fix gave up: {fix_res.reason[:240]}'
                                )
                            break

                    if not sweep_build_ok:
                        return self._finish(
                            WorkflowStatus.FAILED,
                            exit_code=1,
                            reason=sweep_fail_reason or 'all-C++ build stage did not pass',
                        )

                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # Unit 9: u_edd_load_state
                load_res = await self._run_act(
                    ACT_EDD_LOAD_STATE,
                    EddLoadStateInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=corpus,
                        action=inp.action,
                        mode=inp.mode,
                        strategy=inp.strategy,
                        jobs=inp.jobs,
                        dry_run=inp.dry_run,
                    ),
                    EddLoadStateResult,
                    start_to_close_s=300.0,
                    max_attempts=det_attempts,
                )
                if not load_res.ok:
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=1,
                        reason=load_res.reason or 'edd_load_state failed',
                    )
                self._is_baseline = bool(load_res.is_baseline)
                flow_runtime_mode = (load_res.runtime_mode or '').strip().lower()
            else:
                flow_runtime_mode = ''

            # ── Main branch: Baseline vs Bisect vs Per-Stem
            ctrl = self._check_control()
            if ctrl is not None:
                return ctrl

            runtime_mode = flow_runtime_mode or (inp.runtime_mode or 'bisect').strip().lower()

            if (inp.action == 'allcpp' or runtime_mode != 'bisect') and self._is_baseline:
                # Unit 10: u_baseline_build
                self._current_stage = 'runtime'
                bl_build = await self._run_act(
                    ACT_BASELINE_BUILD,
                    BaselineBuildInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=corpus,
                        mode=inp.mode,
                        strategy=inp.strategy,
                        jobs=inp.jobs,
                        dry_run=inp.dry_run,
                        action=inp.action,
                    ),
                    BaselineBuildResult,
                    start_to_close_s=build_timeout,
                    heartbeat_timeout_s=hb_timeout,
                    max_attempts=det_attempts,
                )
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # Unit 11: u_baseline_bench_apply
                self._current_stage = 'runtime'
                bl_apply = await self._run_act(
                    ACT_BASELINE_BENCH_APPLY,
                    BaselineBenchApplyInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=corpus,
                        mode=inp.mode,
                        strategy=inp.strategy,
                        advance=inp.advance,
                        bench_timeout=bench_timeout,
                        build_ok=bl_build.build_ok,
                        log_path=bl_build.log_path,
                        dry_run=inp.dry_run,
                        action=inp.action,
                    ),
                    BaselineBenchApplyResult,
                    start_to_close_s=bench_timeout + 60.0,
                    heartbeat_timeout_s=hb_timeout,
                    max_attempts=det_attempts,
                )
                if not bl_apply.ok:
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=1,
                        reason=bl_apply.reason or f'baseline {bl_apply.bl_status}',
                    )
                if bl_apply.done:
                    await self._run_summary(inp, corpus, det_attempts)
                    return self._finish(
                        WorkflowStatus.COMPLETED,
                        exit_code=0,
                        reason='baseline complete (all stems done or advance=0)',
                    )

                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                self._continued = True
                workflow.continue_as_new(
                    self._next_continue_input(
                        inp,
                        corpus=corpus,
                        is_baseline=False,
                        n_processed=self._n_processed,
                        fix_round_by_key=fix_round_by_key,
                    )
                )

            if runtime_mode == 'bisect' and inp.action != 'allcpp':
                self._current_stage = 'runtime'
                b_res = await self._run_bisect_child(inp, corpus=corpus)
                if b_res.status == WorkflowStatus.ABORTED.value or self._abort_requested:
                    return self._finish(
                        WorkflowStatus.ABORTED,
                        exit_code=1,
                        reason=b_res.reason or self._abort_reason or 'aborted during BisectWorkflow',
                    )
                if b_res.status == WorkflowStatus.PAUSED.value or self._stop_requested:
                    return self._finish(
                        WorkflowStatus.PAUSED,
                        exit_code=PAUSE_EXIT_CODE,
                        reason=b_res.reason or self._stop_reason or 'paused during BisectWorkflow',
                    )
                if b_res.status == WorkflowStatus.FAILED.value or b_res.exit_code != 0:
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=b_res.exit_code or 1,
                        reason=b_res.reason or 'child BisectWorkflow failed',
                    )
                await self._run_summary(inp, corpus, det_attempts)
                return self._finish(
                    WorkflowStatus.COMPLETED,
                    exit_code=0,
                    reason='runtime bisection complete',
                )

            # ── Per-stem branch ──────────────────────────────────────────
            # Unit 12: u_stem_select_setup
            sel_res = await self._run_act(
                ACT_STEM_SELECT_SETUP,
                StemSelectSetupInput(
                    config_path=inp.config_path,
                    repo_root=inp.repo_root,
                    db_path=inp.db_path,
                    corpus=corpus,
                    mode=inp.mode,
                    strategy=inp.strategy,
                    advance=inp.advance,
                    n_processed=self._n_processed,
                ),
                StemSelectSetupResult,
                start_to_close_s=300.0,
                max_attempts=det_attempts,
            )
            if not sel_res.has_stem:
                await self._run_summary(inp, corpus, det_attempts)
                return self._finish(
                    WorkflowStatus.COMPLETED,
                    exit_code=0,
                    reason=sel_res.reason or 'all stems processed',
                )

            self._current_key = sel_res.key
            ctrl = self._check_control()
            if ctrl is not None:
                return ctrl

            # Unit 13: u_stem_build (separated from benchmark)
            self._current_stage = 'runtime'
            stem_fix_round = fix_round_by_key.get(sel_res.key, 0)
            build_res = await self._run_act(
                ACT_STEM_BUILD,
                StemBuildInput(
                    config_path=inp.config_path,
                    repo_root=inp.repo_root,
                    db_path=inp.db_path,
                    corpus=corpus,
                    key=sel_res.key,
                    stem=sel_res.stem,
                    candidate_fp=sel_res.candidate_fp,
                    fix_round=stem_fix_round,
                    mode=inp.mode,
                    strategy=inp.strategy,
                    jobs=inp.jobs,
                    dry_run=inp.dry_run,
                ),
                StemBuildResult,
                start_to_close_s=build_timeout,
                heartbeat_timeout_s=hb_timeout,
                max_attempts=det_attempts,
            )

            # Clean-stop boundary between stem build and stem bench
            ctrl = self._check_control()
            if ctrl is not None:
                return ctrl

            # Unit 14: u_stem_bench_classify (only run runtime verification if build succeeded)
            self._current_stage = 'runtime'
            if build_res.build_ok:
                bench_res = await self._run_act(
                    ACT_STEM_BENCH_CLASSIFY,
                    StemBenchClassifyInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=corpus,
                        key=sel_res.key,
                        stem=sel_res.stem,
                        candidate_fp=sel_res.candidate_fp,
                        fix_round=stem_fix_round,
                        build_ok=build_res.build_ok,
                        log_path=build_res.log_path,
                        mode=inp.mode,
                        strategy=inp.strategy,
                        bench_timeout=bench_timeout,
                        dry_run=inp.dry_run,
                    ),
                    StemBenchClassifyResult,
                    start_to_close_s=bench_timeout + 60.0,
                    heartbeat_timeout_s=hb_timeout,
                    max_attempts=det_attempts,
                )
            else:
                bench_res = StemBenchClassifyResult(
                    stem_result='BUILD_FAIL',
                    fail_details=build_res.fail_details,
                    log_path=build_res.log_path,
                    bench_elapsed=0.0,
                )
            self._n_processed += 1

            ctrl = self._check_control()
            if ctrl is not None:
                return ctrl

            if bench_res.stem_result == 'PASS':
                if inp.dry_run:
                    await self._run_summary(inp, corpus, det_attempts)
                    return self._finish(
                        WorkflowStatus.COMPLETED,
                        exit_code=0,
                        reason='dry_run: stem plan complete',
                    )
                # Unit 15: u_stem_apply_pass
                await self._run_act(
                    ACT_STEM_APPLY_PASS,
                    StemApplyPassInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=corpus,
                        key=sel_res.key,
                        stem=sel_res.stem,
                        mode=inp.mode,
                        strategy=inp.strategy,
                        dry_run=inp.dry_run,
                    ),
                    StemApplyPassResult,
                    start_to_close_s=300.0,
                    max_attempts=det_attempts,
                )
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                if not inp.keep_going:
                    await self._run_summary(inp, corpus, det_attempts)
                    return self._finish(
                        WorkflowStatus.COMPLETED,
                        exit_code=0,
                        reason='stem passed (keep_going=False)',
                    )
            else:
                # Unit 16a: u_stem_record_fail (pre-fix landing, C6)
                rec_res = await self._run_act(
                    ACT_STEM_RECORD_FAIL,
                    StemRecordFailInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=corpus,
                        key=sel_res.key,
                        stem=sel_res.stem,
                        stem_result=bench_res.stem_result,
                        fail_details=bench_res.fail_details,
                        log_path=bench_res.log_path,
                        fix=inp.fix,
                        mode=inp.mode,
                        strategy=inp.strategy,
                    ),
                    StemRecordFailResult,
                    start_to_close_s=120.0,
                    max_attempts=det_attempts,
                )
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                fix_ran = False
                fix_outcome = ''
                if rec_res.should_fix:
                    rnd = fix_round_by_key.get(sel_res.key, 0) + 1
                    fix_round_by_key[sel_res.key] = rnd
                    fix_res = await self._run_fix_child(
                        inp,
                        corpus=corpus,
                        phase='stem',
                        key=sel_res.key,
                        stem=sel_res.stem,
                        baseline=False,
                        fail_status=rec_res.fail_status,
                        fail_details=rec_res.fail_details,
                        log_path=rec_res.log_path,
                        fix_round=rnd,
                        max_fix_attempts=inp.max_fix_attempts,
                        parent_unit_key=(build_res.unit_key if not build_res.build_ok else bench_res.unit_key),
                    )
                    term = self._check_fix_child_terminal(fix_res)
                    if term is not None:
                        return term
                    fix_ran = True
                    fix_outcome = fix_res.fix_outcome

                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # Unit 16b: u_stem_finalize_fail (post-fix decision, C6)
                fin_res = await self._run_act(
                    ACT_STEM_FINALIZE_FAIL,
                    StemFinalizeFailInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=corpus,
                        key=sel_res.key,
                        stem=sel_res.stem,
                        fail_status=rec_res.fail_status,
                        fix_ran=fix_ran,
                        fix_outcome=fix_outcome,
                        keep_going=inp.keep_going,
                        mode=inp.mode,
                        strategy=inp.strategy,
                    ),
                    StemFinalizeFailResult,
                    start_to_close_s=120.0,
                    max_attempts=det_attempts,
                )
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                if not fin_res.continue_loop:
                    await self._run_summary(inp, corpus, det_attempts)
                    return self._finish(
                        WorkflowStatus.COMPLETED,
                        exit_code=0,
                        reason='stem failed (keep_going=False)',
                    )

            # Bounded history: continue_as_new after every completed stem
            self._continued = True
            workflow.continue_as_new(
                self._next_continue_input(
                    inp,
                    corpus=corpus,
                    is_baseline=False,
                    n_processed=self._n_processed,
                    fix_round_by_key=fix_round_by_key,
                )
            )
        except (ActivityError, ChildWorkflowError, CancelledError):
            if self._abort_requested:
                return self._finish(
                    WorkflowStatus.ABORTED,
                    exit_code=1,
                    reason=self._abort_reason or 'aborted',
                )
            raise
