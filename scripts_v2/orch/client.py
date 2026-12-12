"""Temporal client helpers and dev-server lifecycle management (Plan §1, §4.1).

Manages the single-binary Temporal dev server backed by SQLite:
``~/.local/bin/temporal server start-dev --db-filename <repo>/.alforce/temporal.db``
and provides async helpers for connecting, starting, signalling, and querying
ALForce workflows.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

from .signals import (
    AbortPayload,
    DEFAULT_ADDRESS,
    DEFAULT_NAMESPACE,
    DEFAULT_TASK_QUEUE,
    DEFAULT_UI_PORT,
    QUERY_STATUS,
    SIGNAL_ABORT,
    SIGNAL_REQUEST_STOP,
    StopPayload,
)

DEFAULT_TEMPORAL_BIN = Path.home() / '.local' / 'bin' / 'temporal'


def _default_repo_root() -> Path:
    try:
        from edd import config as edd_config
        return Path(edd_config.PROJECT_ROOT).resolve()
    except ImportError:
        return Path(__file__).resolve().parents[2]


def find_temporal_bin(temporal_bin: str | Path | None = None) -> Path:
    """Locate the ``temporal`` CLI binary."""
    if temporal_bin is not None:
        p = Path(temporal_bin).expanduser()
        if p.is_file():
            return p
        raise FileNotFoundError(f'temporal binary not found: {p}')
    if DEFAULT_TEMPORAL_BIN.is_file():
        return DEFAULT_TEMPORAL_BIN
    found = shutil.which('temporal')
    if found:
        return Path(found)
    raise FileNotFoundError(
        f'temporal binary not found at {DEFAULT_TEMPORAL_BIN} or in PATH'
    )


def default_temporal_db_path(repo_root: str | Path | None = None) -> Path:
    root = Path(repo_root).resolve() if repo_root else _default_repo_root()
    return root / '.alforce' / 'temporal.db'


def default_server_pid_path(repo_root: str | Path | None = None) -> Path:
    root = Path(repo_root).resolve() if repo_root else _default_repo_root()
    return root / '.alforce' / 'temporal-server.pid.json'


def parse_address(address: str) -> tuple[str, int]:
    """Split ``host:port`` into ``(host, port)``."""
    host, sep, port_str = address.rpartition(':')
    if not sep or not host:
        raise ValueError(f'invalid Temporal address (expected host:port): {address!r}')
    return host, int(port_str)


def is_port_open(address: str, timeout: float = 0.5) -> bool:
    """Return True if a TCP connection to *address* succeeds."""
    host, port = parse_address(address)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    # Reap if it is a direct child that already exited (avoids zombie false positive).
    try:
        wpid, _ = os.waitpid(pid, os.WNOHANG)
        if wpid == pid:
            return False
    except ChildProcessError:
        pass
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # Check /proc/<pid>/stat for zombie state on Linux.
    try:
        stat = Path(f'/proc/{pid}/stat').read_text(encoding='utf-8')
        rparen = stat.rfind(')')
        if rparen != -1 and stat[rparen + 2:rparen + 3] == 'Z':
            return False
    except OSError:
        pass
    return True


def _read_pid_meta(pid_path: Path) -> dict[str, Any] | None:
    if not pid_path.is_file():
        return None
    try:
        data = json.loads(pid_path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def server_status(
    *,
    repo_root: str | Path | None = None,
    address: str = DEFAULT_ADDRESS,
    pid_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return current Temporal dev server status."""
    pfile = Path(pid_path) if pid_path else default_server_pid_path(repo_root)
    meta = _read_pid_meta(pfile)
    pid = int(meta['pid']) if (meta and 'pid' in meta) else None
    eff_address = str(meta['address']) if (meta and meta.get('address')) else address
    pid_running = _pid_alive(pid) if pid is not None else False
    reachable = is_port_open(eff_address)
    return {
        'running': pid_running or reachable,
        'pid_alive': pid_running,
        'reachable': reachable,
        'pid': pid if pid_running else None,
        'address': eff_address,
        'db_path': str(meta['db_path']) if (meta and meta.get('db_path')) else str(
            default_temporal_db_path(repo_root)
        ),
        'ui_port': int(meta['ui_port']) if (meta and meta.get('ui_port')) else DEFAULT_UI_PORT,
        'pid_path': str(pfile),
    }


def server_up(
    *,
    repo_root: str | Path | None = None,
    db_path: str | Path | None = None,
    address: str = DEFAULT_ADDRESS,
    ui_port: int = DEFAULT_UI_PORT,
    temporal_bin: str | Path | None = None,
    pid_path: str | Path | None = None,
    log_path: str | Path | None = None,
    wait_timeout: float = 20.0,
) -> dict[str, Any]:
    """Start the SQLite-backed Temporal dev server in the background.

    Idempotent: if the server is already running and reachable on *address*,
    returns its status without spawning a second process.
    """
    pfile = Path(pid_path) if pid_path else default_server_pid_path(repo_root)
    db = Path(db_path).expanduser().resolve() if db_path else default_temporal_db_path(repo_root)
    db.parent.mkdir(parents=True, exist_ok=True)
    pfile.parent.mkdir(parents=True, exist_ok=True)

    cur = server_status(repo_root=repo_root, address=address, pid_path=pfile)
    if cur['reachable']:
        cur['already_running'] = True
        return cur

    tbin = find_temporal_bin(temporal_bin)
    host, port = parse_address(address)
    lpath = Path(log_path) if log_path else (db.parent / 'temporal-server.log')
    lpath.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        str(tbin),
        'server',
        'start-dev',
        '--db-filename',
        str(db),
        '--ip',
        host,
        '--port',
        str(port),
        '--ui-port',
        str(ui_port),
    ]

    with lpath.open('a', encoding='utf-8') as log_fh:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    meta = {
        'pid': proc.pid,
        'pgid': os.getpgid(proc.pid),
        'address': address,
        'db_path': str(db),
        'ui_port': int(ui_port),
        'log_path': str(lpath),
        'started_at': time.time(),
    }
    pfile.write_text(json.dumps(meta, indent=2) + '\n', encoding='utf-8')

    deadline = time.monotonic() + wait_timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(
                f'temporal server exited early with rc={proc.returncode} (see {lpath})'
            )
        if is_port_open(address, timeout=0.25):
            st = server_status(repo_root=repo_root, address=address, pid_path=pfile)
            st['already_running'] = False
            st['log_path'] = str(lpath)
            return st
        time.sleep(0.15)

    # Timed out waiting for port: terminate the spawned server so we don't leak it.
    server_down(repo_root=repo_root, pid_path=pfile, timeout=5.0)
    raise TimeoutError(
        f'temporal server did not become reachable at {address} within {wait_timeout}s '
        f'(see {lpath})'
    )


def server_down(
    *,
    repo_root: str | Path | None = None,
    pid_path: str | Path | None = None,
    timeout: float = 10.0,
) -> bool:
    """Stop the Temporal dev server tracked by *pid_path*.

    Returns True if a running server process was stopped, False otherwise.
    """
    pfile = Path(pid_path) if pid_path else default_server_pid_path(repo_root)
    meta = _read_pid_meta(pfile)
    if not meta or 'pid' not in meta:
        if pfile.exists():
            pfile.unlink(missing_ok=True)
        return False

    pid = int(meta['pid'])
    pgid = int(meta.get('pgid', pid))
    if not _pid_alive(pid):
        pfile.unlink(missing_ok=True)
        return False

    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            pfile.unlink(missing_ok=True)
            return True
        time.sleep(0.1)

    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    # Brief wait for process teardown.
    kill_deadline = time.monotonic() + 2.0
    while time.monotonic() < kill_deadline and _pid_alive(pid):
        time.sleep(0.05)

    pfile.unlink(missing_ok=True)
    return True


async def connect_client(
    address: str = DEFAULT_ADDRESS,
    *,
    namespace: str = DEFAULT_NAMESPACE,
    interceptors: list[Any] | None = None,
) -> Any:
    """Connect an async Temporal ``Client`` to *address*."""
    from temporalio.client import Client
    from .telemetry import get_temporal_interceptors

    eff_interceptors = (
        list(interceptors)
        if interceptors is not None
        else get_temporal_interceptors()
    )
    if eff_interceptors:
        return await Client.connect(
            address, namespace=namespace, interceptors=eff_interceptors
        )
    return await Client.connect(address, namespace=namespace)


async def start_workflow(
    client: Any,
    workflow: Any,
    arg: Any,
    *,
    workflow_id: str,
    task_queue: str = DEFAULT_TASK_QUEUE,
    **kwargs: Any,
) -> Any:
    """Start a workflow execution and return its ``WorkflowHandle``."""
    return await client.start_workflow(
        workflow,
        arg,
        id=workflow_id,
        task_queue=task_queue,
        **kwargs,
    )


async def signal_stop(
    client: Any,
    workflow_id: str,
    *,
    reason: str = '',
) -> None:
    """Send cooperative ``request_stop`` signal to *workflow_id*."""
    handle = client.get_workflow_handle(workflow_id)
    await handle.signal(SIGNAL_REQUEST_STOP, StopPayload(reason=reason))


async def signal_abort(
    client: Any,
    workflow_id: str,
    *,
    reason: str = '',
) -> None:
    """Send ``abort`` signal to *workflow_id*."""
    handle = client.get_workflow_handle(workflow_id)
    await handle.signal(SIGNAL_ABORT, AbortPayload(reason=reason))


async def query_status(
    client: Any,
    workflow_id: str,
) -> Any:
    """Query the live status of *workflow_id*."""
    handle = client.get_workflow_handle(workflow_id)
    return await handle.query(QUERY_STATUS)


async def list_running_workflows(
    client: Any,
    *,
    task_queue: str | None = DEFAULT_TASK_QUEUE,
) -> list[str]:
    """Return workflow IDs of all currently RUNNING executions on *task_queue*."""
    query = 'ExecutionStatus="Running"'
    if task_queue:
        query += f' AND TaskQueue="{task_queue}"'
    ids: list[str] = []
    async for wf in client.list_workflows(query=query):
        ids.append(wf.id)
    return ids
