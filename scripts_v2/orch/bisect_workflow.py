"""Temporal ``BisectWorkflow`` — fine-grained 10-unit bisect orchestration (Plan §2.2D).

Strictly sandbox-safe: imports only stdlib, ``temporalio``, ``orch.signals``,
``orch.bisect_types``, and ``orch.fix_types``.  All I/O, builds, benchmarks,
SQLite access, and legacy ``bisect_mods`` calls happen inside activities in
``orch.bisect_activities`` and the ``FixWorkflow`` child workflow.

Exposes :data:`BISECT_WORKFLOW`, :func:`register_bisect_cli`, and
:func:`build_bisect_input` for clean 3-line mounting into ``worker.py`` and
``cli.py`` during integration.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import timedelta
from typing import Any, TypeVar

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, CancelledError, ChildWorkflowError

from .bisect_types import (
    ACT_BISECT_AFTER_FIX,
    ACT_BISECT_ALL_CPP_PROBE_BENCH,
    ACT_BISECT_ALL_CPP_PROBE_BUILD,
    ACT_BISECT_BASELINE,
    ACT_BISECT_BATCH_BENCH_CLASSIFY,
    ACT_BISECT_BATCH_BUILD,
    ACT_BISECT_ENSURE_ORIGIN,
    ACT_BISECT_FINAL_PROBE,
    ACT_BISECT_PREPARE,
    ACT_BISECT_REPORT,
    ACT_RECONCILE_CRASH,
    BisectAfterFixInput,
    BisectAfterFixResult,
    BisectAllCppProbeBenchInput,
    BisectAllCppProbeBenchResult,
    BisectAllCppProbeBuildInput,
    BisectAllCppProbeBuildResult,
    BisectBaselineInput,
    BisectBaselineResult,
    BisectBatchBenchClassifyInput,
    BisectBatchBenchClassifyResult,
    BisectBatchBuildInput,
    BisectBatchBuildResult,
    BisectEnsureOriginInput,
    BisectEnsureOriginResult,
    BisectFinalProbeInput,
    BisectFinalProbeResult,
    BisectPrepareInput,
    BisectPrepareResult,
    BisectReconcileInput,
    BisectReportInput,
    BisectReportResult,
    BisectWorkflowInput,
    BisectWorkflowResult,
)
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
from .wf_ids import child_fix_workflow_id

T = TypeVar('T')

AGENT_EXIT_CODE = 75
PAUSE_EXIT_CODE = 76


@workflow.defn(name='BisectWorkflow')
class BisectWorkflow:
    """Fine-grained bisect workflow with ``FixWorkflow`` child and ``continue_as_new``."""

    def __init__(self) -> None:
        self._status: str = WorkflowStatus.RUNNING.value
        self._current_unit: str = ''
        self._batches_processed: int = 0
        self._clean_count: int = 0
        self._bad_stems: list[str] = []
        self._fix_round: int = 0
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
        """Return live bisect progress snapshot."""
        return {
            'status': self._status,
            'current_unit': self._current_unit,
            'batches_processed': self._batches_processed,
            'clean_count': self._clean_count,
            'bad_stems': list(self._bad_stems),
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

    def _finish(
        self,
        status: WorkflowStatus,
        *,
        exit_code: int = 0,
        bad_stems: list[str] | None = None,
        clean_count: int | None = None,
        reason: str = '',
    ) -> BisectWorkflowResult:
        self._status = status.value
        if bad_stems is not None:
            self._bad_stems = list(bad_stems)
        if clean_count is not None:
            self._clean_count = int(clean_count)
        self._reason = reason
        return BisectWorkflowResult(
            status=status.value,
            exit_code=exit_code,
            bad_stems=list(self._bad_stems),
            clean_count=self._clean_count,
            batches_processed=self._batches_processed,
            reason=reason,
        )

    def _check_control(self) -> BisectWorkflowResult | None:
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
    async def run(self, inp: BisectWorkflowInput) -> BisectWorkflowResult:
        info = workflow.info()
        det_attempts = max(1, int(inp.deterministic_max_attempts))
        track_lifecycle = getattr(info, 'parent', None) is None and bool(inp.repo_root or inp.db_path)
        self._current_stage = 'runtime' if (inp.setup_done or inp.embedded_in_edd) else 'setup'
        self._continued = False
        res: BisectWorkflowResult | None = None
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
                            workflow_type='bisect',
                            corpus=inp.corpus,
                            stage=self._current_stage,
                            action='bisect',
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

    async def _run_inner(self, inp: BisectWorkflowInput) -> BisectWorkflowResult:
        info = workflow.info()
        det_attempts = max(1, int(inp.deterministic_max_attempts))
        build_timeout = float(inp.build_timeout) if inp.build_timeout > 0 else 3600.0
        bench_timeout = float(inp.bench_timeout) if inp.bench_timeout > 0 else 3600.0
        agent_timeout = float(inp.agent_timeout) if inp.agent_timeout > 0 else 7200.0
        hb_timeout = float(inp.heartbeat_timeout) if inp.heartbeat_timeout > 0 else 300.0

        self._batches_processed = int(inp.batches_processed)
        self._fix_round = int(inp.fix_round)
        batches_this_run = 0

        try:
            # ── Setup phase (skipped after continue_as_new) ──────────────
            if not inp.setup_done:
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # Crash reconciliation on fresh start (Plan §4.3)
                if inp.repo_root and not inp.embedded_in_edd:
                    await self._run_act(
                        ACT_RECONCILE_CRASH,
                        BisectReconcileInput(
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            dry_run=inp.dry_run,
                        ),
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
                            config_path=inp.config_path,
                            phase='enter',
                            workflow_type='bisect',
                            corpus=inp.corpus,
                            stage='setup',
                            action='bisect',
                            agent=inp.agent,
                        ),
                        dict,
                        start_to_close_s=60.0,
                        max_attempts=det_attempts,
                    )
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # Unit 1: u_bisect_ensure_origin (skipped when embedded in EddWorkflow)
                if not inp.embedded_in_edd:
                    origin_res = await self._run_act(
                        ACT_BISECT_ENSURE_ORIGIN,
                        BisectEnsureOriginInput(
                            config_path=inp.config_path,
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            corpus=inp.corpus,
                            mode=inp.mode,
                            jobs=inp.jobs,
                            dry_run=inp.dry_run,
                        ),
                        BisectEnsureOriginResult,
                        start_to_close_s=build_timeout,
                        heartbeat_timeout_s=hb_timeout,
                        max_attempts=det_attempts,
                    )
                    if not origin_res.ok:
                        return self._finish(
                            WorkflowStatus.FAILED,
                            exit_code=1,
                            reason=origin_res.reason or 'ensure_origin failed',
                        )
                    ctrl = self._check_control()
                    if ctrl is not None:
                        return ctrl

                # Unit 2: u_bisect_prepare
                prep_res = await self._run_act(
                    ACT_BISECT_PREPARE,
                    BisectPrepareInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=inp.corpus,
                        mode=inp.mode,
                        agent=inp.agent,
                        fix=inp.fix,
                        resume=inp.resume,
                        all_cpp=inp.all_cpp,
                        target=list(inp.target),
                        batch_size=inp.batch_size,
                        jobs=inp.jobs,
                        strategy=inp.strategy,
                        dry_run=inp.dry_run,
                        parent_workflow_id=inp.parent_workflow_id,
                        embedded_in_edd=inp.embedded_in_edd,
                    ),
                    BisectPrepareResult,
                    start_to_close_s=build_timeout,
                    heartbeat_timeout_s=hb_timeout,
                    max_attempts=1 if inp.fix else det_attempts,
                )
                if prep_res.agent_failed:
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=AGENT_EXIT_CODE,
                        reason=prep_res.reason or 'agent failed during prepare',
                    )
                if not prep_res.ok:
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=1,
                        reason=prep_res.reason or 'bisect_prepare failed',
                    )
                self._fix_round = max(self._fix_round, int(prep_res.initial_fix_round))
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # Units 3 & 4: u_bisect_all_cpp_probe_build -> bench (fresh --all-cpp)
                if inp.all_cpp and not prep_res.resume_mode:
                    self._current_stage = 'runtime' if inp.embedded_in_edd else 'build'
                    pbuild_res = await self._run_act(
                        ACT_BISECT_ALL_CPP_PROBE_BUILD,
                        BisectAllCppProbeBuildInput(
                            config_path=inp.config_path,
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            corpus=inp.corpus,
                            mode=inp.mode,
                            all_cpp=True,
                            jobs=inp.jobs,
                            strategy=inp.strategy,
                            dry_run=inp.dry_run,
                            parent_workflow_id=inp.parent_workflow_id,
                            embedded_in_edd=inp.embedded_in_edd,
                        ),
                        BisectAllCppProbeBuildResult,
                        start_to_close_s=build_timeout,
                        heartbeat_timeout_s=hb_timeout,
                        max_attempts=det_attempts,
                    )
                    ctrl = self._check_control()
                    if ctrl is not None:
                        return ctrl

                    self._current_stage = 'runtime'
                    pbench_res = await self._run_act(
                        ACT_BISECT_ALL_CPP_PROBE_BENCH,
                        BisectAllCppProbeBenchInput(
                            config_path=inp.config_path,
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            corpus=inp.corpus,
                            mode=inp.mode,
                            all_cpp=True,
                            build_ok=pbuild_res.build_ok,
                            fail_details=pbuild_res.fail_details,
                            log_path=pbuild_res.log_path,
                            jobs=inp.jobs,
                            strategy=inp.strategy,
                            dry_run=inp.dry_run,
                            parent_workflow_id=inp.parent_workflow_id,
                            embedded_in_edd=inp.embedded_in_edd,
                        ),
                        BisectAllCppProbeBenchResult,
                        start_to_close_s=bench_timeout,
                        heartbeat_timeout_s=hb_timeout,
                        max_attempts=det_attempts,
                    )
                    self._clean_count = pbench_res.clean_count
                    ctrl = self._check_control()
                    if ctrl is not None:
                        return ctrl

                # Unit 5: u_bisect_baseline (conditional, --resume only)
                if prep_res.resume_mode:
                    self._current_stage = 'runtime'
                    bl_res = await self._run_act(
                        ACT_BISECT_BASELINE,
                        BisectBaselineInput(
                            config_path=inp.config_path,
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            corpus=inp.corpus,
                            mode=inp.mode,
                            jobs=inp.jobs,
                            strategy=inp.strategy,
                            dry_run=inp.dry_run,
                            parent_workflow_id=inp.parent_workflow_id,
                            embedded_in_edd=inp.embedded_in_edd,
                        ),
                        BisectBaselineResult,
                        start_to_close_s=build_timeout + bench_timeout,
                        heartbeat_timeout_s=hb_timeout,
                        max_attempts=det_attempts,
                    )
                    self._clean_count = bl_res.clean_count
                    if not bl_res.ok:
                        return self._finish(
                            WorkflowStatus.FAILED,
                            exit_code=1,
                            reason=bl_res.reason or 'bisect baseline failed',
                        )
                    ctrl = self._check_control()
                    if ctrl is not None:
                        return ctrl

            # ── Main bisect loop ─────────────────────────────────────────
            while True:
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                if inp.max_batches > 0 and self._batches_processed >= inp.max_batches:
                    break

                if (
                    inp.continue_as_new_every > 0
                    and batches_this_run >= inp.continue_as_new_every
                ):
                    self._continued = True
                    workflow.continue_as_new(
                        BisectWorkflowInput(
                            config_path=inp.config_path,
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            corpus=inp.corpus,
                            mode=inp.mode,
                            agent=inp.agent,
                            fix=inp.fix,
                            resume=True,
                            all_cpp=inp.all_cpp,
                            target=list(inp.target),
                            batch_size=inp.batch_size,
                            max_batches=inp.max_batches,
                            continue_as_new_every=inp.continue_as_new_every,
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
                            setup_done=True,
                            batches_processed=self._batches_processed,
                            fix_round=self._fix_round,
                            parent_workflow_id=inp.parent_workflow_id,
                            parent_unit_key=inp.parent_unit_key,
                            embedded_in_edd=inp.embedded_in_edd,
                        )
                    )

                # Unit 6: u_bisect_batch_build
                self._current_stage = 'runtime'
                bbuild_res = await self._run_act(
                    ACT_BISECT_BATCH_BUILD,
                    BisectBatchBuildInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=inp.corpus,
                        mode=inp.mode,
                        batch_size=inp.batch_size,
                        jobs=inp.jobs,
                        strategy=inp.strategy,
                        dry_run=inp.dry_run,
                        parent_workflow_id=inp.parent_workflow_id,
                        embedded_in_edd=inp.embedded_in_edd,
                    ),
                    BisectBatchBuildResult,
                    start_to_close_s=build_timeout,
                    heartbeat_timeout_s=hb_timeout,
                    max_attempts=det_attempts,
                )
                if not bbuild_res.has_batch:
                    break

                # Clean-stop boundary after batch build (batch still peeked on queue)
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

                # Unit 7: u_bisect_batch_bench_classify
                self._current_stage = 'runtime'
                cls_res = await self._run_act(
                    ACT_BISECT_BATCH_BENCH_CLASSIFY,
                    BisectBatchBenchClassifyInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=inp.corpus,
                        mode=inp.mode,
                        fix=inp.fix,
                        batch_size=inp.batch_size,
                        jobs=inp.jobs,
                        strategy=inp.strategy,
                        batch=list(bbuild_res.batch),
                        batch_level=bbuild_res.batch_level,
                        cur_layer=bbuild_res.cur_layer,
                        cur_seq=bbuild_res.cur_seq,
                        cur_parent=bbuild_res.cur_parent,
                        build_ok=bbuild_res.build_ok,
                        fail_details=bbuild_res.fail_details,
                        log_path=bbuild_res.log_path,
                        dry_run=inp.dry_run,
                        parent_workflow_id=inp.parent_workflow_id,
                        embedded_in_edd=inp.embedded_in_edd,
                        build_unit_key=bbuild_res.unit_key,
                        batch_parent_unit_key=bbuild_res.parent_unit_key,
                        retest_anchor_uk=bbuild_res.retest_anchor_uk,
                        layer_total=bbuild_res.layer_total,
                        slice_start=bbuild_res.slice_start,
                        slice_end=bbuild_res.slice_end,
                        split_depth=bbuild_res.split_depth,
                        is_retest=bbuild_res.is_retest,
                        focus_tests=list(bbuild_res.focus_tests),
                    ),
                    BisectBatchBenchClassifyResult,
                    start_to_close_s=bench_timeout,
                    heartbeat_timeout_s=hb_timeout,
                    max_attempts=det_attempts,
                )
                self._batches_processed += 1
                batches_this_run += 1
                self._clean_count = cls_res.clean_count

                if cls_res.agent_failed:
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=AGENT_EXIT_CODE,
                        reason=cls_res.reason or 'agent failed during batch classify',
                    )
                if cls_res.global_fail or not cls_res.ok:
                    return self._finish(
                        WorkflowStatus.FAILED,
                        exit_code=1,
                        reason=cls_res.reason or cls_res.fail_details or 'global build failure',
                    )

                if cls_res.needs_fix:
                    # Clean-stop boundary before launching FixWorkflow child
                    ctrl = self._check_control()
                    if ctrl is not None:
                        return ctrl

                    self._fix_round += 1
                    child_wf_id = child_fix_workflow_id(
                        info.workflow_id,
                        corpus=inp.corpus or inp.config_path,
                        phase='bisect',
                        stem_or_key=cls_res.stem or cls_res.key,
                        fix_round=self._fix_round,
                    )
                    self._child_workflow_id = child_wf_id
                    self._current_unit = 'FixWorkflow'
                    fix_input = FixWorkflowInput(
                        config_path=inp.config_path,
                        repo_root=inp.repo_root,
                        db_path=inp.db_path,
                        corpus=inp.corpus,
                        key=cls_res.key,
                        stem=cls_res.stem,
                        baseline=False,
                        fail_status=cls_res.fail_status,
                        fail_details=cls_res.fail_details,
                        log_path=cls_res.log_path,
                        agent=inp.agent,
                        mode=inp.mode,
                        strategy=inp.strategy,
                        max_verify_retries=inp.max_verify_retries,
                        max_fix_attempts=inp.max_fix_attempts,
                        max_tdd_iterations=inp.max_tdd_iterations,
                        fix_round=self._fix_round,
                        dry_run=inp.dry_run,
                        jobs=inp.jobs,
                        verify_timeout=bench_timeout,
                        agent_timeout=agent_timeout,
                        heartbeat_interval=inp.heartbeat_interval,
                        heartbeat_timeout=hb_timeout,
                        deterministic_max_attempts=det_attempts,
                        parent_workflow_id=info.workflow_id,
                        parent_unit_key=cls_res.unit_key,
                        stage=stage_for_fail_status(cls_res.fail_status, phase='bisect'),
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
                        fix_res = await child_handle
                    finally:
                        self._active_child = None
                        self._current_unit = ''

                    if fix_res.status == WorkflowStatus.ABORTED.value or self._abort_requested:
                        return self._finish(
                            WorkflowStatus.ABORTED,
                            exit_code=1,
                            reason=fix_res.reason or self._abort_reason or 'FixWorkflow aborted',
                        )
                    if fix_res.status == WorkflowStatus.PAUSED.value or self._stop_requested:
                        return self._finish(
                            WorkflowStatus.PAUSED,
                            exit_code=PAUSE_EXIT_CODE,
                            reason=fix_res.reason or self._stop_reason or 'paused after FixWorkflow',
                        )
                    if (
                        fix_res.exit_code == AGENT_EXIT_CODE
                        or fix_res.fix_outcome == 'agent_failed'
                    ):
                        return self._finish(
                            WorkflowStatus.FAILED,
                            exit_code=AGENT_EXIT_CODE,
                            reason=fix_res.reason or 'FixWorkflow agent failed',
                        )

                    # Unit 8: u_bisect_after_fix
                    after_res = await self._run_act(
                        ACT_BISECT_AFTER_FIX,
                        BisectAfterFixInput(
                            config_path=inp.config_path,
                            repo_root=inp.repo_root,
                            db_path=inp.db_path,
                            corpus=inp.corpus,
                            mode=inp.mode,
                            strategy=inp.strategy,
                            jobs=inp.jobs,
                            key=cls_res.key,
                            batch_level=bbuild_res.batch_level,
                            cur_layer=bbuild_res.cur_layer,
                            cur_seq=bbuild_res.cur_seq,
                            cur_parent=bbuild_res.cur_parent,
                            fix_outcome=fix_res.fix_outcome,
                            fail_details=cls_res.fail_details,
                            build_unit_key=bbuild_res.unit_key,
                            retest_anchor_uk=bbuild_res.retest_anchor_uk,
                            layer_total=bbuild_res.layer_total,
                            slice_start=bbuild_res.slice_start,
                            slice_end=bbuild_res.slice_end,
                            split_depth=bbuild_res.split_depth,
                        ),
                        BisectAfterFixResult,
                        start_to_close_s=120.0,
                        max_attempts=det_attempts,
                    )
                    self._clean_count = after_res.clean_count

                # Clean-stop boundary after batch classify / after_fix
                ctrl = self._check_control()
                if ctrl is not None:
                    return ctrl

            # ── Finalize phase: report -> final_probe ────────────────────
            # Unit 9: u_bisect_report
            rep_res = await self._run_act(
                ACT_BISECT_REPORT,
                BisectReportInput(
                    config_path=inp.config_path,
                    repo_root=inp.repo_root,
                    db_path=inp.db_path,
                    corpus=inp.corpus,
                    mode=inp.mode,
                    strategy=inp.strategy,
                    jobs=inp.jobs,
                ),
                BisectReportResult,
                start_to_close_s=120.0,
                max_attempts=det_attempts,
            )
            self._bad_stems = list(rep_res.bad_stems)
            self._clean_count = rep_res.clean_count

            ctrl = self._check_control()
            if ctrl is not None:
                return ctrl

            # Unit 10: u_bisect_final_probe
            fp_res = await self._run_act(
                ACT_BISECT_FINAL_PROBE,
                BisectFinalProbeInput(
                    config_path=inp.config_path,
                    repo_root=inp.repo_root,
                    db_path=inp.db_path,
                    corpus=inp.corpus,
                    mode=inp.mode,
                    all_cpp=inp.all_cpp,
                    jobs=inp.jobs,
                    strategy=inp.strategy,
                    dry_run=inp.dry_run,
                    parent_workflow_id=inp.parent_workflow_id,
                    embedded_in_edd=inp.embedded_in_edd,
                ),
                BisectFinalProbeResult,
                start_to_close_s=build_timeout + bench_timeout,
                heartbeat_timeout_s=hb_timeout,
                max_attempts=det_attempts,
            )
            if fp_res.applicable and not fp_res.ok:
                return self._finish(
                    WorkflowStatus.FAILED,
                    exit_code=1,
                    bad_stems=rep_res.bad_stems,
                    clean_count=rep_res.clean_count,
                    reason=fp_res.reason or 'final all-C++ probe failed',
                )

            return self._finish(
                WorkflowStatus.COMPLETED,
                exit_code=0,
                bad_stems=rep_res.bad_stems,
                clean_count=rep_res.clean_count,
            )
        except (ActivityError, ChildWorkflowError, CancelledError):
            if self._abort_requested:
                return self._finish(
                    WorkflowStatus.ABORTED,
                    exit_code=1,
                    reason=self._abort_reason or 'aborted',
                )
            raise


BISECT_WORKFLOW = BisectWorkflow


def register_bisect_cli(parser: argparse.ArgumentParser) -> None:
    """Register bisect-specific CLI flags on an ``alforce run/resume`` parser."""
    parser.add_argument(
        '--batches',
        type=int,
        default=3,
        help='Batches per bisect level (default: 3)',
    )
    parser.add_argument(
        '--max-batches',
        type=int,
        default=0,
        help='Maximum bisect batches to process (0 = unlimited)',
    )
    parser.add_argument(
        '--all-cpp',
        action='store_true',
        help='Start by testing all stems as C++, then bisect on failure',
    )
    parser.add_argument(
        '--bisect-target',
        nargs='*',
        default=['PASS'],
        help='Stem states to bisect (default: PASS)',
    )


def build_bisect_input(args: argparse.Namespace) -> BisectWorkflowInput:
    """Build a :class:`BisectWorkflowInput` from parsed CLI arguments."""
    from pathlib import Path
    from edd.config import fix_attempt_budget
    from edd.store import resolve_corpus

    config_path = (
        str(Path(args.config).resolve())
        if getattr(args, 'config', None)
        else ''
    )
    repo_root = (
        str(Path(args.repo_root).resolve())
        if getattr(args, 'repo_root', None)
        else ''
    )
    db_path = (
        str(Path(args.db).resolve())
        if getattr(args, 'db', None)
        else ''
    )
    raw_target = getattr(args, 'bisect_target', None)
    if raw_target is None:
        raw_target = getattr(args, 'target', None)
    if isinstance(raw_target, str):
        target_list = [raw_target]
    elif raw_target:
        target_list = list(raw_target)
    else:
        target_list = ['PASS']

    batch_size = getattr(args, 'batches', None)
    if batch_size is None:
        batch_size = getattr(args, 'batch_size', 3)

    return BisectWorkflowInput(
        config_path=config_path,
        repo_root=repo_root,
        db_path=db_path,
        corpus=resolve_corpus(getattr(args, 'corpus', '') or '', config_path, fallback=''),
        mode=getattr(args, 'mode', 'release') or 'release',
        agent=getattr(args, 'agent', '') or '',
        fix=bool(getattr(args, 'fix', False)),
        resume=bool(getattr(args, 'resume', False)),
        all_cpp=bool(getattr(args, 'all_cpp', False)),
        target=target_list,
        batch_size=int(batch_size),
        max_fix_attempts=fix_attempt_budget(getattr(args, 'max_fix_attempts', None)),
        max_batches=int(getattr(args, 'max_batches', 0) or 0),
        dry_run=bool(getattr(args, 'dry_run', False)),
        jobs=int(getattr(args, 'jobs', 16) or 16),
        strategy=getattr(args, 'strategy', 'overwrite') or 'overwrite',
    )
