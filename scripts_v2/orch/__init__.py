"""ALForce Temporal orchestration infrastructure (P3).

Only ``signals`` is imported eagerly so Temporal workflow modules can import
``orch.signals`` or ``orch.ctx_shim`` inside the workflow sandbox without
pulling in I/O / subprocess / sqlite3 modules.  All other package-level
exports are loaded lazily via :func:`__getattr__`.
"""

from importlib import import_module
from typing import Any

from .signals import (
    ABORTED,
    AbortPayload,
    COMPLETED,
    DEFAULT_ADDRESS,
    DEFAULT_NAMESPACE,
    DEFAULT_TASK_QUEUE,
    DEFAULT_UI_PORT,
    FAILED,
    PAUSED,
    QUERY_STATUS,
    RUNNING,
    SIGNAL_ABORT,
    SIGNAL_REQUEST_STOP,
    StopPayload,
    UnitResult,
    UnitStatus,
    WorkflowStatus,
)

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    'register_orch_subcommands': ('.cli', 'register_orch_subcommands'),
    'connect_client': ('.client', 'connect_client'),
    'default_server_pid_path': ('.client', 'default_server_pid_path'),
    'default_temporal_db_path': ('.client', 'default_temporal_db_path'),
    'find_temporal_bin': ('.client', 'find_temporal_bin'),
    'list_running_workflows': ('.client', 'list_running_workflows'),
    'query_status': ('.client', 'query_status'),
    'server_down': ('.client', 'server_down'),
    'server_status': ('.client', 'server_status'),
    'server_up': ('.client', 'server_up'),
    'signal_abort': ('.client', 'signal_abort'),
    'signal_stop': ('.client', 'signal_stop'),
    'start_workflow': ('.client', 'start_workflow'),
    'BISECT_ACTIVITIES': ('.bisect_activities', 'BISECT_ACTIVITIES'),
    'BisectWorkflow': ('.bisect_workflow', 'BisectWorkflow'),
    'BisectWorkflowInput': ('.bisect_types', 'BisectWorkflowInput'),
    'BisectWorkflowResult': ('.bisect_types', 'BisectWorkflowResult'),
    'CtxShim': ('.ctx_shim', 'CtxShim'),
    'WorkflowConfig': ('.ctx_shim', 'WorkflowConfig'),
    'EDD_ACTIVITIES': ('.edd_activities', 'EDD_ACTIVITIES'),
    'EddWorkflow': ('.edd_workflow', 'EddWorkflow'),
    'EddWorkflowInput': ('.edd_types', 'EddWorkflowInput'),
    'EddWorkflowResult': ('.edd_types', 'EddWorkflowResult'),
    'FIX_ACTIVITIES': ('.fix_activities', 'FIX_ACTIVITIES'),
    'FixWorkflow': ('.fix_workflow', 'FixWorkflow'),
    'FixWorkflowInput': ('.fix_types', 'FixWorkflowInput'),
    'FixWorkflowResult': ('.fix_types', 'FixWorkflowResult'),
    'OtelAgentTracer': ('.telemetry', 'OtelAgentTracer'),
    'get_temporal_interceptors': ('.telemetry', 'get_temporal_interceptors'),
    'get_tracer': ('.telemetry', 'get_tracer'),
    'is_tracing_enabled': ('.telemetry', 'is_tracing_enabled'),
    'setup_tracing': ('.telemetry', 'setup_tracing'),
    'shutdown_tracing': ('.telemetry', 'shutdown_tracing'),
    'ReconcileCrashInput': ('.unit', 'ReconcileCrashInput'),
    'UNIT_TRAILER_KEY': ('.unit', 'UNIT_TRAILER_KEY'),
    'UnitHandle': ('.unit', 'UnitHandle'),
    'append_unit_trailer': ('.unit', 'append_unit_trailer'),
    'find_commits_with_unit_trailer': ('.unit', 'find_commits_with_unit_trailer'),
    'format_unit_trailer': ('.unit', 'format_unit_trailer'),
    'kill_process_group': ('.unit', 'kill_process_group'),
    'pgid_is_alive': ('.unit', 'pgid_is_alive'),
    'reconcile_crash': ('.unit', 'reconcile_crash'),
    'run_unit': ('.unit', 'run_unit'),
    'salvage_and_rollback': ('.unit', 'salvage_and_rollback'),
    'u_reconcile_crash': ('.unit', 'u_reconcile_crash'),
    'WorkerController': ('.worker', 'WorkerController'),
    'default_activities': ('.worker', 'default_activities'),
    'run_worker': ('.worker', 'run_worker'),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
    mod_name, attr_name = target
    mod = import_module(mod_name, __name__)
    val = getattr(mod, attr_name)
    globals()[name] = val
    return val


__all__ = [
    'ABORTED',
    'AbortPayload',
    'COMPLETED',
    'DEFAULT_ADDRESS',
    'DEFAULT_NAMESPACE',
    'DEFAULT_TASK_QUEUE',
    'DEFAULT_UI_PORT',
    'FAILED',
    'PAUSED',
    'QUERY_STATUS',
    'RUNNING',
    'SIGNAL_ABORT',
    'SIGNAL_REQUEST_STOP',
    'StopPayload',
    'UnitResult',
    'UnitStatus',
    'WorkflowStatus',
    *_LAZY_EXPORTS.keys(),
]
