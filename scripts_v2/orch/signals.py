"""Temporal signal/query names, terminal statuses, and serializable payloads.

Kept strictly pure-Python (no I/O, no subprocess, no sqlite3) so Temporal
workflows can import this module directly inside the workflow sandbox.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

# Temporal connection & queue defaults
DEFAULT_ADDRESS = '127.0.0.1:7233'
DEFAULT_UI_PORT = 8233
DEFAULT_NAMESPACE = 'default'
DEFAULT_TASK_QUEUE = 'alforce'

# Workflow signal names (Plan §4.1)
SIGNAL_REQUEST_STOP = 'request_stop'
SIGNAL_ABORT = 'abort'

# Workflow query names
QUERY_STATUS = 'status'

# Shared Temporal activity names
ACT_RECONCILE_CRASH = 'u_reconcile_crash'
ACT_WF_LIFECYCLE = 'u_wf_lifecycle'


def stage_for_fail_status(fail_status: str = '', *, phase: str = '') -> str:
    """Map an EDD/Bisect failure status or phase to 'convert' / 'build' / 'runtime'."""
    ph = (phase or '').lower()
    fs = (fail_status or '').upper()
    if ph in ('f2c', 'convert') or fs == 'F2C_FAIL':
        return 'convert'
    if ph in ('build', 'sweep_build') or fs == 'BUILD_FAIL':
        return 'build'
    if ph in ('runtime', 'bench', 'bisect', 'stem', 'sweep_bench') or fs in (
        'DIFF',
        'CRASHED',
        'TIMEOUT',
        'RUNTIME_FAIL',
    ):
        return 'runtime'
    return 'build' if (ph or fs) else ''

# Terminal / lifecycle workflow status constants
RUNNING = 'RUNNING'
COMPLETED = 'COMPLETED'
PAUSED = 'PAUSED'
ABORTED = 'ABORTED'
FAILED = 'FAILED'


class WorkflowStatus(str, Enum):
    """Lifecycle and terminal statuses for ALForce Temporal workflows."""

    RUNNING = RUNNING
    COMPLETED = COMPLETED
    PAUSED = PAUSED
    ABORTED = ABORTED
    FAILED = FAILED


class UnitStatus(str, Enum):
    """Status values stored in ``state.db``'s ``units`` table."""

    RUNNING = 'running'
    COMPLETED = 'completed'
    ABORTED = 'aborted'
    CRASHED = 'crashed'
    FAILED = 'failed'


@dataclass
class WorkflowLifecycleInput:
    """Payload for ``u_wf_lifecycle`` (top-level enter/exit recording)."""

    repo_root: str = ''
    db_path: str = ''
    config_path: str = ''
    phase: str = 'enter'
    workflow_type: str = ''
    corpus: str = ''
    stage: str = ''
    action: str = ''
    agent: str = ''
    status: str = 'completed'
    reason: str = ''
    exit_code: int = 0
    parent_workflow_id: str = ''


@dataclass
class StopPayload:
    """Payload for ``request_stop`` signal."""

    reason: str = ''


@dataclass
class AbortPayload:
    """Payload for ``abort`` signal."""

    reason: str = ''


@dataclass
class UnitResult:
    """JSON-serializable return value from any checkpointed unit activity."""

    unit_key: str
    status: str = UnitStatus.COMPLETED.value
    data: dict[str, Any] = field(default_factory=dict)
    git_commit: str = ''
    skipped: bool = False
    error: str = ''
