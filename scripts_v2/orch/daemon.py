"""POSIX detached daemon launcher and flock-based PID lock helpers."""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import signal
import subprocess
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Iterator

_SYSTEMD_OK_CACHE: bool | None = None
_SYSTEMD_OOM_CONTINUE_CACHE: bool | None = None


def pid_is_alive(pid: int) -> bool:
    """Return True if *pid* refers to a live, non-zombie OS process."""
    if pid <= 0:
        return False
    with suppress(ChildProcessError, OSError):
        os.waitpid(pid, os.WNOHANG)
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    stat_path = Path(f'/proc/{pid}/stat')
    try:
        stat_text = stat_path.read_text(encoding='utf-8', errors='replace')
        rparen = stat_text.rfind(')')
        if rparen != -1:
            rest = stat_text[rparen + 1 :].lstrip()
            if rest and rest[0] in ('Z', 'X'):
                return False
    except OSError:
        pass
    return True


def read_live_pid(pid_path: Path) -> int | None:
    """Read an integer PID from *pid_path* and return it only if alive."""
    try:
        lines = pid_path.read_text(encoding='utf-8').splitlines()
        if not lines:
            return None
        pid = int(lines[0].strip())
    except (OSError, ValueError):
        return None
    return pid if pid_is_alive(pid) else None


@contextmanager
def acquire_pid_lock(pid_path: Path) -> Iterator[int]:
    """Hold an exclusive non-blocking flock on *pid_path* containing our PID."""
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    fh = pid_path.open('a+', encoding='utf-8')
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            existing = read_live_pid(pid_path)
            msg = (
                f'already running (pid={existing})'
                if existing is not None
                else f'already running ({pid_path})'
            )
            raise RuntimeError(msg) from None
        fh.seek(0)
        fh.truncate()
        fh.write(f'{os.getpid()}\n')
        fh.flush()
        yield os.getpid()
    finally:
        with suppress(OSError):
            fh.seek(0)
            fh.truncate()
        with suppress(OSError):
            pid_path.unlink()
        with suppress(OSError):
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        with suppress(OSError):
            fh.close()


def _systemd_scope_prefix(unit_name: str = '') -> list[str]:
    """Return ``systemd-run --user --scope`` prefix when usable, else ``[]``.

    Sets ``-p OOMPolicy=continue`` when supported so an OOM-kill of a child
    test binary inside the daemon scope does not cause systemd's default
    ``OOMPolicy=stop`` to SIGTERM the worker itself.
    """
    global _SYSTEMD_OK_CACHE, _SYSTEMD_OOM_CONTINUE_CACHE
    if os.environ.get('ALFORCE_NO_SYSTEMD_SCOPE', '').strip() == '1':
        return []
    if shutil.which('systemd-run') is None:
        return []
    runtime_dir = os.environ.get('XDG_RUNTIME_DIR', '').strip()
    if not runtime_dir or not (Path(runtime_dir) / 'bus').exists():
        return []
    if _SYSTEMD_OK_CACHE is None:
        try:
            probe = subprocess.run(
                [
                    'systemd-run',
                    '--user',
                    '--scope',
                    '--quiet',
                    '-p',
                    'OOMPolicy=continue',
                    'true',
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3.0,
                check=False,
            )
            if probe.returncode == 0:
                _SYSTEMD_OK_CACHE = True
                _SYSTEMD_OOM_CONTINUE_CACHE = True
            else:
                fallback = subprocess.run(
                    ['systemd-run', '--user', '--scope', '--quiet', 'true'],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3.0,
                    check=False,
                )
                _SYSTEMD_OK_CACHE = fallback.returncode == 0
                _SYSTEMD_OOM_CONTINUE_CACHE = False
        except (OSError, subprocess.SubprocessError):
            _SYSTEMD_OK_CACHE = False
            _SYSTEMD_OOM_CONTINUE_CACHE = False
    if not _SYSTEMD_OK_CACHE:
        return []
    cmd = ['systemd-run', '--user', '--scope', '--quiet']
    if _SYSTEMD_OOM_CONTINUE_CACHE:
        cmd.extend(['-p', 'OOMPolicy=continue'])
    if unit_name:
        cmd.append(f'--unit={unit_name}')
    return cmd


def _tail_text(path: Path, max_bytes: int = 2048) -> str:
    try:
        data = path.read_bytes()
        return data[-max_bytes:].decode('utf-8', errors='replace').strip()
    except OSError:
        return ''


def spawn_detached(
    cmd: list[str],
    *,
    cwd: Path,
    log_path: Path,
    pid_path: Path | None = None,
    startup_wait_s: float = 1.5,
    use_systemd_scope: bool = True,
    unit_name: str = '',
) -> tuple[int, str]:
    """Spawn *cmd* detached from stdin/stdout/stderr and caller session/scope."""
    if pid_path is not None:
        live = read_live_pid(pid_path)
        if live is not None:
            raise RuntimeError(f'already running (pid={live})')

    log_path.parent.mkdir(parents=True, exist_ok=True)
    prefix = _systemd_scope_prefix(unit_name) if use_systemd_scope else []
    full_cmd = [*prefix, *cmd]
    with log_path.open('ab') as log_fh:
        proc = subprocess.Popen(
            full_cmd,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )

    deadline = time.monotonic() + max(0.0, float(startup_wait_s))
    while time.monotonic() < deadline:
        rc = proc.poll()
        if rc is not None:
            tail = _tail_text(log_path)
            raise RuntimeError(
                f'daemon exited early (rc={rc})' + (f': {tail}' if tail else '')
            )
        if pid_path is not None:
            live_pid = read_live_pid(pid_path)
            if live_pid is not None:
                return live_pid, str(log_path)
        time.sleep(0.05)

    rc = proc.poll()
    if rc is not None:
        tail = _tail_text(log_path)
        raise RuntimeError(
            f'daemon exited early (rc={rc})' + (f': {tail}' if tail else '')
        )
    if pid_path is not None:
        live_pid = read_live_pid(pid_path)
        if live_pid is not None:
            return live_pid, str(log_path)
    return proc.pid, str(log_path)


def stop_pid_file(pid_path: Path, *, timeout: float = 10.0) -> bool:
    """Stop a daemon tracked by *pid_path* (SIGTERM then SIGKILL fallback)."""
    pid = read_live_pid(pid_path)
    if pid is None:
        with suppress(OSError):
            pid_path.unlink(missing_ok=True)
        return False

    try:
        pgid = os.getpgid(pid)
    except OSError:
        pgid = 0

    def _send(sig: int) -> None:
        if pgid == pid:
            try:
                os.killpg(pgid, sig)
                return
            except (ProcessLookupError, PermissionError, OSError):
                pass
        with suppress(ProcessLookupError, PermissionError, OSError):
            os.kill(pid, sig)

    _send(signal.SIGTERM)
    deadline = time.monotonic() + max(0.1, float(timeout))
    while time.monotonic() < deadline:
        if not pid_is_alive(pid):
            with suppress(OSError):
                pid_path.unlink(missing_ok=True)
            return True
        time.sleep(0.05)

    _send(signal.SIGKILL)
    kill_deadline = time.monotonic() + 2.0
    while time.monotonic() < kill_deadline and pid_is_alive(pid):
        time.sleep(0.05)

    with suppress(OSError):
        pid_path.unlink(missing_ok=True)
    return True


def inspect_daemons(
    ps_text: str | None = None,
    *,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Inspect Temporal, worker, monitor, MCP, and foreground ``run --wait`` processes."""
    if ps_text is None:
        proc = subprocess.run(
            ['ps', '-eo', 'pid=,ppid=,pgid=,sid=,tty=,comm=,args='],
            text=True,
            capture_output=True,
            timeout=10,
            check=True,
        )
        ps_text = proc.stdout

    entries: list[dict[str, Any]] = []
    comm_by_pid: dict[int, str] = {}
    for raw_line in ps_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 6)
        if len(parts) < 7:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            pgid = int(parts[2])
            sid = int(parts[3])
        except ValueError:
            continue
        tty, comm, args = parts[4], parts[5], parts[6]
        comm_by_pid[pid] = comm
        entries.append({
            'pid': pid,
            'ppid': ppid,
            'pgid': pgid,
            'sid': sid,
            'tty': tty,
            'comm': comm,
            'args': args,
        })

    root_str = str(repo_root.resolve()) if repo_root is not None else ''
    groups: dict[str, list[dict[str, Any]]] = {
        'temporal': [],
        'worker': [],
        'monitor': [],
        'mcp': [],
        'run_wait': [],
    }

    for entry in entries:
        args = entry['args']
        pid = entry['pid']
        ppid = entry['ppid']
        ppid_comm = comm_by_pid.get(ppid, '')
        detached = (
            entry['tty'] == '?'
            and entry['pgid'] == entry['sid'] == pid
            and (ppid == 1 or ppid_comm == 'systemd')
        )
        rec: dict[str, Any] = {
            'pid': pid,
            'ppid': ppid,
            'ppid_comm': ppid_comm,
            'pgid': entry['pgid'],
            'sid': entry['sid'],
            'tty': entry['tty'],
            'detached': detached,
            'args': args,
        }

        if 'temporal server start-dev' in args:
            if root_str and '/.alforce/temporal.db' in args and root_str not in args:
                continue
            groups['temporal'].append(rec)
        elif re.search(r'\balforce_cli\.py\s+worker\b', args):
            groups['worker'].append(rec)
        elif re.search(r'\balforce_cli\.py\s+monitor\b', args):
            groups['monitor'].append(rec)
        elif re.search(r'\balforce_cli\.py\s+mcp\b', args):
            groups['mcp'].append(rec)
        elif re.search(r'\balforce_cli\.py\s+(run|resume)\b', args) and '--wait' in args:
            groups['run_wait'].append(rec)

    warnings: list[str] = []
    if not groups['temporal']:
        warnings.append('no temporal server running')
    if not groups['worker']:
        warnings.append('no worker running')
    elif len(groups['worker']) > 1:
        pids = [str(p['pid']) for p in groups['worker']]
        warnings.append(f"multiple workers running: {', '.join(pids)}")
    if not groups['monitor']:
        warnings.append('no monitor running')
    elif len(groups['monitor']) > 1:
        pids = [str(p['pid']) for p in groups['monitor']]
        warnings.append(f"multiple monitors running: {', '.join(pids)}")
    if not groups['mcp']:
        warnings.append('no mcp server running')
    elif len(groups['mcp']) > 1:
        pids = [str(p['pid']) for p in groups['mcp']]
        warnings.append(f"multiple mcp servers running: {', '.join(pids)}")

    for role in ('temporal', 'worker', 'monitor', 'mcp'):
        for p in groups[role]:
            if not p['detached']:
                warnings.append(
                    f"{role} pid={p['pid']} is attached (ppid={p['ppid']}, tty={p['tty']})"
                )

    for p in groups['run_wait']:
        warnings.append(
            f"foreground run --wait client pid={p['pid']} attached to ppid={p['ppid']}"
        )

    return {**groups, 'warnings': warnings}
