"""Temporal worker runner with two-stage SIGINT/SIGTERM handling (Plan §4.1).

Signal semantics:
- First ``SIGTERM`` or ``SIGINT``: send ``request_stop`` to all running
  workflows on the task queue, then shut down the worker gracefully so
  in-flight activities finish cleanly at the next unit boundary.
- Second ``SIGINT``: send ``abort`` to all running workflows and cancel
  the worker immediately (activities receive ``CancelledError`` via heartbeat).
"""

from __future__ import annotations

import asyncio
import signal
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable, Sequence

from temporalio.worker import Worker

from .bisect_activities import BISECT_ACTIVITIES
from .bisect_workflow import BisectWorkflow
from .client import (
    connect_client,
    list_running_workflows,
    signal_abort,
    signal_stop,
)
from .edd_activities import EDD_ACTIVITIES
from .edd_workflow import EddWorkflow
from .fix_activities import FIX_ACTIVITIES
from .fix_workflow import FixWorkflow
from .signals import DEFAULT_ADDRESS, DEFAULT_NAMESPACE, DEFAULT_TASK_QUEUE
from .tdd_activities import TDD_ACTIVITIES
from .tdd_workflow import TddWorkflow
from .unit import reconcile_crash, u_reconcile_crash, u_wf_lifecycle


class WorkerController:
    """Coordinates two-stage signal handling for a running Temporal worker."""

    def __init__(
        self,
        client: Any,
        worker: Any,
        *,
        task_queue: str = DEFAULT_TASK_QUEUE,
        on_log: Callable[[str], None] | None = None,
    ):
        self.client = client
        self.worker = worker
        self.task_queue = task_queue
        self._log = on_log or (lambda msg: print(msg, file=sys.stderr, flush=True))
        self.stop_count = 0
        self.abort_count = 0
        self._worker_task: asyncio.Task[Any] | None = None
        self._shutdown_task: asyncio.Task[Any] | None = None

    def attach_task(self, task: asyncio.Task[Any]) -> None:
        self._worker_task = task

    async def handle_signal(self, signum: int) -> str:
        """Process ``SIGINT`` / ``SIGTERM`` and return ``'stop'`` or ``'abort'``."""
        is_sigint = signum == signal.SIGINT
        if self.stop_count == 0 or not is_sigint:
            self.stop_count += 1
            self._log(
                f'[orch.worker] signal {signum}: sending request_stop to active '
                f'workflows on {self.task_queue!r} and shutting down at unit boundary'
            )
            await self._signal_all(abort=False, reason=f'worker signal {signum}')
            if self._shutdown_task is None or self._shutdown_task.done():
                self._shutdown_task = asyncio.create_task(self.worker.shutdown())
            return 'stop'

        self.abort_count += 1
        self._log(
            f'[orch.worker] second SIGINT: sending abort to active workflows '
            f'on {self.task_queue!r}'
        )
        await self._signal_all(abort=True, reason='worker second SIGINT')
        if self._worker_task is not None and not self._worker_task.done():
            self._worker_task.cancel()
        return 'abort'

    async def _signal_all(self, *, abort: bool, reason: str) -> list[str]:
        try:
            wf_ids = await list_running_workflows(
                self.client, task_queue=self.task_queue
            )
        except Exception as exc:
            self._log(f'[orch.worker] failed to list running workflows: {exc}')
            return []
        signalled: list[str] = []
        for wf_id in wf_ids:
            try:
                if abort:
                    await signal_abort(self.client, wf_id, reason=reason)
                else:
                    await signal_stop(self.client, wf_id, reason=reason)
                signalled.append(wf_id)
            except Exception as exc:
                self._log(f'[orch.worker] failed to signal {wf_id}: {exc}')
        return signalled


def default_workflows() -> list[type]:
    """Return built-in orchestration workflows registered on every worker."""
    return [TddWorkflow, FixWorkflow, EddWorkflow, BisectWorkflow]


def default_activities() -> list[Callable[..., Any]]:
    """Return built-in orchestration activities registered on every worker."""
    return [
        u_reconcile_crash,
        u_wf_lifecycle,
        *TDD_ACTIVITIES,
        *FIX_ACTIVITIES,
        *EDD_ACTIVITIES,
        *BISECT_ACTIVITIES,
    ]


async def run_worker(
    *,
    client: Any = None,
    address: str = DEFAULT_ADDRESS,
    namespace: str = DEFAULT_NAMESPACE,
    task_queue: str = DEFAULT_TASK_QUEUE,
    workflows: Sequence[type] = (),
    activities: Sequence[Callable[..., Any]] | None = None,
    max_workers: int = 8,
    graceful_shutdown_timeout: float = 3600.0,
    install_signals: bool = True,
    interceptors: Sequence[Any] | None = None,
    reconcile_on_start: bool = False,
    repo_root: Path | None = None,
    db_path: Path | None = None,
) -> WorkerController:
    """Connect (if needed) and run a Temporal worker until shutdown."""
    from .telemetry import get_temporal_interceptors

    eff_interceptors = (
        list(interceptors)
        if interceptors is not None
        else get_temporal_interceptors()
    )
    if client is None:
        client = await connect_client(
            address, namespace=namespace, interceptors=eff_interceptors
        )
        worker_interceptors: list[Any] = []
    else:
        # When caller passes an existing client (already connected via
        # connect_client with interceptors), only attach explicit overrides.
        worker_interceptors = list(interceptors) if interceptors is not None else []

    wf_list = list(default_workflows())
    for wf in workflows:
        if wf not in wf_list:
            wf_list.append(wf)

    if reconcile_on_start:
        from edd import store as store_mod
        eff_root = repo_root or Path(__file__).resolve().parents[2]
        eff_db = db_path if db_path is not None else store_mod.db_path_for_repo(eff_root)
        if eff_db.is_file():
            try:
                live_wf_ids = await list_running_workflows(client, task_queue=task_queue)
            except Exception as exc:
                import sys
                print(
                    f'[worker] skipping startup reconcile_crash: '
                    f'failed to list running workflows: {exc}',
                    file=sys.stderr,
                )
            else:
                reconcile_crash(
                    eff_root,
                    eff_db,
                    active_workflow_ids=live_wf_ids,
                )

    act_list = list(default_activities())
    if activities is not None:
        for fn in activities:
            if fn not in act_list:
                act_list.append(fn)

    executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix='alforce-act')
    worker_kwargs: dict[str, Any] = {
        'task_queue': task_queue,
        'workflows': wf_list,
        'activities': act_list,
        'activity_executor': executor,
        'graceful_shutdown_timeout': timedelta(seconds=graceful_shutdown_timeout),
    }
    if worker_interceptors:
        worker_kwargs['interceptors'] = worker_interceptors
    worker = Worker(client, **worker_kwargs)
    controller = WorkerController(client, worker, task_queue=task_queue)

    loop = asyncio.get_running_loop()
    installed: list[int] = []
    if install_signals:
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(
                    sig,
                    lambda s=sig: asyncio.create_task(controller.handle_signal(s)),
                )
                installed.append(sig)
            except (NotImplementedError, RuntimeError):
                pass

    worker_task = asyncio.create_task(worker.run())
    controller.attach_task(worker_task)
    try:
        await worker_task
    except asyncio.CancelledError:
        pass
    finally:
        for sig in installed:
            try:
                loop.remove_signal_handler(sig)
            except (NotImplementedError, RuntimeError):
                pass
        executor.shutdown(wait=False)
    return controller
