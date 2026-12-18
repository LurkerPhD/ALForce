"""CLI subcommands for Temporal server, worker, and workflow control (Plan §4.1).

Exposes :func:`register_orch_subcommands` so ``scripts_v2/alforce_cli.py`` can
mount ``server``, ``worker``, ``run``, ``stop``, ``abort``, and ``resume`` in
two lines without merge conflicts across lanes.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from edd.config import fix_attempt_budget

from . import daemon

from .client import (
    connect_client,
    is_port_open,
    list_running_workflows,
    server_down,
    server_status,
    server_up,
    signal_abort,
    signal_stop,
    start_workflow,
)
from .ctx_shim import WorkflowConfig
from .edd_types import EddWorkflowInput
from .fix_types import FixWorkflowInput
from .wf_ids import normalize_lang, top_workflow_id
from .signals import (
    DEFAULT_ADDRESS,
    DEFAULT_NAMESPACE,
    DEFAULT_TASK_QUEUE,
    DEFAULT_UI_PORT,
)
from .tdd_types import TddWorkflowInput
from .worker import run_worker

_WORKFLOW_ALIASES: dict[str, str] = {
    'tdd': 'TddWorkflow',
    'fix': 'FixWorkflow',
    'edd': 'EddWorkflow',
    'bisect': 'BisectWorkflow',
}


def _resolve_workflow_name(args: argparse.Namespace) -> str:
    target = getattr(args, 'target', None)
    if target:
        return _WORKFLOW_ALIASES.get(target.lower(), target)
    return str(args.workflow)


def _resolve_cli_corpus(corpus: str, config_path: str) -> str:
    from edd.store import resolve_corpus
    return resolve_corpus(corpus, config_path, fallback='')


def _build_tdd_input(args: argparse.Namespace) -> TddWorkflowInput:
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
    max_iter = getattr(args, 'max_iterations', None)
    if max_iter is None:
        max_iter = getattr(args, 'max_iter', 100)
    return TddWorkflowInput(
        repo_root=repo_root,
        db_path=db_path,
        agent=getattr(args, 'agent', '') or '',
        max_iterations=int(max_iter),
        focus_entry_id=getattr(args, 'entry', None),
        dry_run=bool(getattr(args, 'dry_run', False)),
        jobs=int(getattr(args, 'jobs', 16)),
        verify_timeout=float(getattr(args, 'verify_timeout', 3600.0)),
        agent_timeout=float(getattr(args, 'agent_timeout', 7200.0)),
        corpus=_resolve_cli_corpus(getattr(args, 'corpus', '') or '', ''),
        stage=getattr(args, 'stage', '') or '',
        supervisor_hint=getattr(args, 'supervisor_hint', '') or '',
    )


def _build_fix_input(args: argparse.Namespace) -> FixWorkflowInput:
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
    key = getattr(args, 'key', '') or ''
    stem = getattr(args, 'stem', '') or (key.rsplit('/', 1)[-1] if key else '')
    max_tdd = getattr(args, 'max_iterations', None)
    if max_tdd is None:
        max_tdd = getattr(args, 'max_iter', 100)
    corpus = _resolve_cli_corpus(getattr(args, 'corpus', '') or '', config_path)
    return FixWorkflowInput(
        config_path=config_path,
        repo_root=repo_root,
        db_path=db_path,
        corpus=corpus,
        key=key,
        stem=stem,
        baseline=bool(getattr(args, 'baseline', False)),
        fail_status=getattr(args, 'fail_status', '') or '',
        fail_details=getattr(args, 'fail_details', '') or '',
        log_path=getattr(args, 'log_path', '') or '',
        agent=getattr(args, 'agent', '') or '',
        mode=getattr(args, 'mode', 'debug'),
        strategy=getattr(args, 'strategy', 'overwrite'),
        max_verify_retries=int(getattr(args, 'max_verify_retries', 3)),
        max_fix_attempts=fix_attempt_budget(getattr(args, 'max_fix_attempts', None)),
        max_tdd_iterations=int(max_tdd),
        fix_round=int(getattr(args, 'fix_round', 1)),
        dry_run=bool(getattr(args, 'dry_run', False)),
        jobs=int(getattr(args, 'jobs', 16)),
        verify_timeout=float(getattr(args, 'verify_timeout', 3600.0)),
        agent_timeout=float(getattr(args, 'agent_timeout', 7200.0)),
        supervisor_hint=getattr(args, 'supervisor_hint', '') or '',
    )


def _build_edd_input(
    args: argparse.Namespace, *, is_resume: bool = False
) -> EddWorkflowInput:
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
    action = getattr(args, 'action', '') or ('resume' if is_resume else 'resume')
    max_tdd = getattr(args, 'max_iterations', None)
    if max_tdd is None:
        max_tdd = getattr(args, 'max_iter', 100)
    corpus = _resolve_cli_corpus(getattr(args, 'corpus', '') or '', config_path)
    return EddWorkflowInput(
        config_path=config_path,
        repo_root=repo_root,
        db_path=db_path,
        corpus=corpus,
        action=action,
        mode=getattr(args, 'mode', 'debug'),
        agent=getattr(args, 'agent', '') or '',
        strategy=getattr(args, 'strategy', 'overwrite'),
        fix=bool(getattr(args, 'fix', False)),
        keep_going=bool(getattr(args, 'keep_going', False)),
        advance=getattr(args, 'advance', None),
        fresh=bool(getattr(args, 'fresh', False)) and not is_resume,
        dry_run=bool(getattr(args, 'dry_run', False)),
        sweep_benchmark=bool(getattr(args, 'sweep_benchmark', False)),
        runtime_mode=getattr(args, 'runtime_mode', 'bisect') or 'bisect',
        bisect_batches=int(getattr(args, 'batches', 3)),
        jobs=int(getattr(args, 'jobs', 16)),
        max_verify_retries=int(getattr(args, 'max_verify_retries', 3)),
        max_fix_attempts=fix_attempt_budget(getattr(args, 'max_fix_attempts', None)),
        max_tdd_iterations=int(max_tdd),
        verify_timeout=float(getattr(args, 'verify_timeout', 3600.0)),
        agent_timeout=float(getattr(args, 'agent_timeout', 7200.0)),
    )


def _default_workflow_id(
    workflow: str,
    config_path: str | None,
    args: argparse.Namespace | None = None,
) -> str:
    ts = time.strftime('%m%d_%H%M%S')
    raw_lang = getattr(args, 'wf_lang', None) if args is not None else None
    lang = normalize_lang(raw_lang or os.environ.get('ALFORCE_WF_ID_LANG'))
    corpus = (getattr(args, 'corpus', '') or '') if args is not None else ''
    if not corpus and config_path:
        corpus = config_path
    return top_workflow_id(
        workflow,
        corpus=corpus,
        action=getattr(args, 'action', 'resume') if args is not None else 'resume',
        fix=bool(getattr(args, 'fix', False)) if args is not None else False,
        entry_id=(getattr(args, 'entry', None) or '') if args is not None else '',
        stem=(getattr(args, 'stem', '') or getattr(args, 'key', '') or '') if args is not None else '',
        phase='baseline' if (args is not None and getattr(args, 'baseline', False)) else '',
        ts=ts,
        lang=lang,
    )


def _build_wf_config(args: argparse.Namespace) -> WorkflowConfig:
    return WorkflowConfig(
        config_path=str(Path(args.config).resolve()) if args.config else '',
        repo_root=str(Path(args.repo_root).resolve()) if getattr(args, 'repo_root', None) else '',
        db_path=str(Path(args.db).resolve()) if getattr(args, 'db', None) else '',
        corpus=_resolve_cli_corpus(getattr(args, 'corpus', '') or '', ''),
        mode=getattr(args, 'mode', 'debug'),
        strategy=getattr(args, 'strategy', 'overwrite'),
        agent=getattr(args, 'agent', '') or '',
        dry_run=bool(getattr(args, 'dry_run', False)),
        fix=bool(getattr(args, 'fix', False)),
        keep_going=bool(getattr(args, 'keep_going', False)),
        advance=getattr(args, 'advance', None),
        max_iter=int(getattr(args, 'max_iter', 10)),
        entry_id=getattr(args, 'entry', None),
    )


def _resolve_stack_root(args: argparse.Namespace) -> Path:
    raw = getattr(args, 'repo_root', None)
    return Path(raw).resolve() if raw else Path(__file__).resolve().parents[2]


def _wait_mcp_ready(host: str, port: int, pid: int, timeout: float = 5.0) -> bool:
    endpoint = f'{host}:{int(port)}'
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not daemon.pid_is_alive(pid):
            return False
        if is_port_open(endpoint, timeout=0.2):
            return True
        time.sleep(0.1)
    return False


def _ensure_db_initialized(root: Path, db_path: Path | None) -> Path:
    """Stamp ``history_base = HEAD`` when creating a brand-new state DB.

    Without ``history_base``, the first ``reconcile_crash`` run scans up to
    500 prior git commits with ``ALForce-Unit:`` trailers and backfills them
    as ``workflow_id=''`` units under ``Global`` in Watch. Existing databases
    are never modified.
    """
    from edd import store as store_mod
    from util.git_utils import git_head

    target = (
        db_path.resolve()
        if db_path is not None
        else store_mod.db_path_for_repo(root)
    )
    if target.exists():
        return target
    head = git_head(root)
    if not head or head == 'HEAD':
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    with store_mod.Store(target) as db:
        db.meta.set('history_base', head)
    return target


def _cmd_server_up(args: argparse.Namespace) -> int:
    from edd import supervisor_api

    root = _resolve_stack_root(args)
    t_info = server_up(
        repo_root=root,
        db_path=args.db_filename,
        address=args.address,
        ui_port=args.ui_port,
        temporal_bin=args.temporal_bin,
        wait_timeout=args.wait_timeout,
    )

    db_arg = getattr(args, 'db', None)
    db_p = Path(db_arg).resolve() if db_arg else None
    _ensure_db_initialized(root, db_p)
    mcp_host = str(getattr(args, 'mcp_host', supervisor_api.DEFAULT_MCP_HOST))
    mcp_port = int(getattr(args, 'mcp_port', supervisor_api.DEFAULT_MCP_PORT))
    mcp_path = str(getattr(args, 'mcp_path', supervisor_api.DEFAULT_MCP_PATH))
    cli_entry = root / 'scripts_v2' / 'alforce_cli.py'

    daemons_before = daemon.inspect_daemons(repo_root=root)

    # 1. Worker
    worker_pid_file = root / '.alforce' / 'worker.pid'
    worker_log_file = root / '.alforce' / 'worker.log'
    existing_workers = daemons_before.get('worker') or []
    live_worker_pid = daemon.read_live_pid(worker_pid_file)
    if existing_workers or live_worker_pid is not None:
        worker_info = {
            'already_running': True,
            'pids': [p['pid'] for p in existing_workers] or ([live_worker_pid] if live_worker_pid else []),
            'log_path': str(worker_log_file),
            'pid_file': str(worker_pid_file),
        }
    else:
        if not getattr(args, 'skip_preflight', False):
            errors = _run_worker_preflight(root, db_p)
            if errors:
                for err in errors:
                    print(f'[worker preflight] {err}', file=sys.stderr)
                return 2
        w_cmd = [
            sys.executable, '-u', str(cli_entry), 'worker',
            '--address', str(args.address),
            '--namespace', str(args.namespace),
            '--task-queue', str(args.task_queue),
            '--pid-file', str(worker_pid_file),
            '--repo-root', str(root),
            '--skip-preflight',
        ]
        if db_p is not None:
            w_cmd.extend(['--db', str(db_p)])
        w_pid, w_log = daemon.spawn_detached(
            w_cmd, cwd=root, log_path=worker_log_file, pid_path=worker_pid_file,
        )
        worker_info = {
            'already_running': False,
            'pids': [w_pid],
            'log_path': w_log,
            'pid_file': str(worker_pid_file),
        }

    # 2. Monitor
    mon_pid_file = root / '.alforce' / 'monitor.pid'
    mon_log_file = root / '.alforce' / 'monitor.log'
    existing_monitors = daemons_before.get('monitor') or []
    live_mon_pid = daemon.read_live_pid(mon_pid_file)
    if existing_monitors or live_mon_pid is not None:
        mon_info = {
            'already_running': True,
            'pids': [p['pid'] for p in existing_monitors] or ([live_mon_pid] if live_mon_pid else []),
            'log_path': str(mon_log_file),
            'pid_file': str(mon_pid_file),
        }
    else:
        m_cmd = [
            sys.executable, '-u', str(cli_entry), 'monitor',
            '--address', str(args.address),
            '--mcp-host', mcp_host,
            '--mcp-port', str(mcp_port),
            '--repo-root', str(root),
            '--pid-file', str(mon_pid_file),
        ]
        if db_p is not None:
            m_cmd.extend(['--db', str(db_p)])
        m_pid, m_log = daemon.spawn_detached(
            m_cmd, cwd=root, log_path=mon_log_file, pid_path=mon_pid_file,
        )
        mon_info = {
            'already_running': False,
            'pids': [m_pid],
            'log_path': m_log,
            'pid_file': str(mon_pid_file),
        }

    # 3. MCP (streamable-http)
    mcp_pid_file = root / '.alforce' / 'mcp.pid'
    mcp_log_file = root / '.alforce' / 'mcp.log'
    existing_mcps = daemons_before.get('mcp') or []
    live_mcp_pid = daemon.read_live_pid(mcp_pid_file)
    mcp_endpoint = f'{mcp_host}:{mcp_port}'
    mcp_url = f'http://{mcp_endpoint}{mcp_path}'
    if existing_mcps or live_mcp_pid is not None or is_port_open(mcp_endpoint, timeout=0.2):
        mcp_info = {
            'already_running': True,
            'pids': [p['pid'] for p in existing_mcps] or ([live_mcp_pid] if live_mcp_pid else []),
            'url': mcp_url,
            'reachable': is_port_open(mcp_endpoint, timeout=0.3),
            'log_path': str(mcp_log_file),
            'pid_file': str(mcp_pid_file),
        }
    else:
        c_cmd = [
            sys.executable, '-u', str(cli_entry), 'mcp',
            '--host', mcp_host,
            '--port', str(mcp_port),
            '--path', mcp_path,
            '--address', str(args.address),
            '--repo-root', str(root),
            '--pid-file', str(mcp_pid_file),
        ]
        if db_p is not None:
            c_cmd.extend(['--db', str(db_p)])
        c_pid, c_log = daemon.spawn_detached(
            c_cmd, cwd=root, log_path=mcp_log_file, pid_path=mcp_pid_file,
            startup_wait_s=0.5,
        )
        if not _wait_mcp_ready(mcp_host, mcp_port, c_pid, timeout=5.0):
            daemon.stop_pid_file(mcp_pid_file, timeout=2.0)
            print(f'[mcp daemon] failed to listen on {mcp_endpoint} (see {c_log})', file=sys.stderr)
            return 2
        mcp_info = {
            'already_running': False,
            'pids': [c_pid],
            'url': mcp_url,
            'reachable': True,
            'log_path': c_log,
            'pid_file': str(mcp_pid_file),
        }

    result = {
        'temporal': t_info,
        'worker': worker_info,
        'monitor': mon_info,
        'mcp': mcp_info,
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for role, info_map in (
            ('temporal', t_info),
            ('worker', worker_info),
            ('monitor', mon_info),
            ('mcp', mcp_info),
        ):
            st = 'already running' if info_map.get('already_running') else 'started'
            extra = (
                f"address={t_info['address']}"
                if role == 'temporal'
                else f"pids={info_map.get('pids')}"
            )
            if role == 'mcp':
                extra += f" url={mcp_url}"
            print(f'{role}: {st} ({extra})')
    return 0


async def _running_workflow_ids(address: str, namespace: str, task_queue: str) -> list[str]:
    client = await connect_client(address, namespace=namespace)
    return await list_running_workflows(client, task_queue=task_queue)


def _cmd_server_down(args: argparse.Namespace) -> int:
    root = _resolve_stack_root(args)
    force = bool(getattr(args, 'force', False))
    address = str(getattr(args, 'address', DEFAULT_ADDRESS))
    namespace = str(getattr(args, 'namespace', DEFAULT_NAMESPACE))
    task_queue = str(getattr(args, 'task_queue', DEFAULT_TASK_QUEUE))

    if not force:
        t_cur = server_status(repo_root=root, address=address)
        if t_cur.get('reachable'):
            try:
                running = asyncio.run(_running_workflow_ids(address, namespace, task_queue))
            except Exception:
                running = []
            if running:
                print(
                    f'Refusing server down while workflow(s) are running: {", ".join(running)}. '
                    'Stop workflows first or pass --force.',
                    file=sys.stderr,
                )
                return 2

    stopped = {
        'mcp': daemon.stop_pid_file(root / '.alforce' / 'mcp.pid', timeout=args.timeout),
        'monitor': daemon.stop_pid_file(root / '.alforce' / 'monitor.pid', timeout=args.timeout),
        'worker': daemon.stop_pid_file(root / '.alforce' / 'worker.pid', timeout=args.timeout),
        'temporal': server_down(repo_root=root, timeout=args.timeout),
    }

    if args.json:
        print(json.dumps({'stopped': stopped}, indent=2))
    else:
        for role in ('mcp', 'monitor', 'worker', 'temporal'):
            label = 'stopped' if stopped[role] else 'not running'
            print(f'{role}: {label}')
    return 0


def _cmd_server_status(args: argparse.Namespace) -> int:
    from edd import supervisor_api

    root = _resolve_stack_root(args)
    t_info = server_status(repo_root=root, address=args.address)
    mcp_host = str(getattr(args, 'mcp_host', supervisor_api.DEFAULT_MCP_HOST))
    mcp_port = int(getattr(args, 'mcp_port', supervisor_api.DEFAULT_MCP_PORT))
    mcp_path = str(getattr(args, 'mcp_path', supervisor_api.DEFAULT_MCP_PATH))
    mcp_endpoint = f'{mcp_host}:{mcp_port}'
    mcp_reachable = is_port_open(mcp_endpoint, timeout=0.5)
    daemons = daemon.inspect_daemons(repo_root=root)

    status_payload = {
        'temporal': t_info,
        'worker': daemons.get('worker') or [],
        'monitor': daemons.get('monitor') or [],
        'mcp': {
            'processes': daemons.get('mcp') or [],
            'reachable': mcp_reachable,
            'url': f'http://{mcp_endpoint}{mcp_path}',
        },
        'warnings': daemons.get('warnings') or [],
    }
    all_up = (
        bool(t_info['reachable'])
        and bool(status_payload['worker'])
        and bool(status_payload['monitor'])
        and bool(status_payload['mcp']['processes'])
        and mcp_reachable
    )
    if args.json:
        print(json.dumps(status_payload, indent=2))
    else:
        print(
            f"temporal: {'RUNNING' if t_info['reachable'] else 'STOPPED'} "
            f"(address={t_info['address']}, pid={t_info['pid']})"
        )
        print(f"worker:   {'RUNNING' if status_payload['worker'] else 'STOPPED'} (count={len(status_payload['worker'])})")
        print(f"monitor:  {'RUNNING' if status_payload['monitor'] else 'STOPPED'} (count={len(status_payload['monitor'])})")
        print(
            f"mcp:      {'RUNNING' if (status_payload['mcp']['processes'] and mcp_reachable) else 'STOPPED'} "
            f"(url={status_payload['mcp']['url']}, reachable={mcp_reachable})"
        )
        for w in status_payload['warnings']:
            print(f'warning:  {w}')
    return 0 if all_up else 1


def _run_worker_preflight(
    repo_root: Path, db_path: Path | None = None,
) -> list[str]:
    """Run fast in-process static invariant and store checks before worker boot."""
    import importlib
    import subprocess
    import sys

    errors: list[str] = []
    scripts_v2_dir = repo_root / 'scripts_v2'
    if not scripts_v2_dir.is_dir():
        scripts_v2_dir = Path(__file__).resolve().parents[1]

    sdir_str = str(scripts_v2_dir)
    if sdir_str not in sys.path:
        sys.path.insert(0, sdir_str)

    watch_path = scripts_v2_dir / 'edd' / 'watch.py'
    if watch_path.is_file():
        watch_gate = importlib.import_module('util.check_watch_presentation_only')
        errors.extend(watch_gate.check_file(watch_path))

    if (scripts_v2_dir / 'util' / 'check_harness_invariants.py').is_file():
        inv_gate = importlib.import_module('util.check_harness_invariants')
        errors.extend(inv_gate.check_repo(scripts_v2_dir))

    from edd import store as store_mod

    resolved_db = (
        db_path.resolve()
        if db_path is not None
        else store_mod.db_path_for_repo(repo_root)
    )
    if resolved_db.is_file():
        try:
            with store_mod.Store(resolved_db) as s:
                for issue in s.check():
                    errors.append(f'db check: {issue}')
        except Exception as exc:
            errors.append(f'db check failed: {exc}')

    if (repo_root / '.git').exists():
        proc = subprocess.run(
            ['git', '-C', str(repo_root), 'status', '--porcelain', '--', 'scripts_v2/'],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            print(
                '[WARN] scripts_v2/ has uncommitted edits; commit changes before production runs',
                file=sys.stderr,
            )

    return errors


def _cmd_worker(args: argparse.Namespace) -> int:
    root = Path(
        getattr(args, 'repo_root', None) or Path(__file__).resolve().parents[2]
    ).resolve()
    db_arg = getattr(args, 'db', None)
    db_p = Path(db_arg).resolve() if db_arg else None
    _ensure_db_initialized(root, db_p)
    pid_arg = getattr(args, 'pid_file', None)
    pid_p = Path(pid_arg).resolve() if pid_arg else (root / '.alforce' / 'worker.pid')
    log_arg = getattr(args, 'log_file', None)
    log_p = Path(log_arg).resolve() if log_arg else (root / '.alforce' / 'worker.log')

    if not getattr(args, 'skip_preflight', False):
        errors = _run_worker_preflight(root, db_p)
        if errors:
            for err in errors:
                print(f'[worker preflight] {err}', file=sys.stderr)
            return 2

    if getattr(args, 'daemon', False):
        cli_entry = root / 'scripts_v2' / 'alforce_cli.py'
        child_cmd = [
            sys.executable,
            '-u',
            str(cli_entry),
            'worker',
            '--address',
            str(args.address),
            '--namespace',
            str(args.namespace),
            '--task-queue',
            str(args.task_queue),
            '--max-workers',
            str(args.max_workers),
            '--graceful-timeout',
            str(args.graceful_timeout),
            '--pid-file',
            str(pid_p),
            '--repo-root',
            str(root),
            '--skip-preflight',
        ]
        if db_p is not None:
            child_cmd.extend(['--db', str(db_p)])
        try:
            pid, log_str = daemon.spawn_detached(
                child_cmd,
                cwd=root,
                log_path=log_p,
                pid_path=pid_p,
            )
        except RuntimeError as exc:
            print(f'[worker daemon] {exc}', file=sys.stderr)
            return 2
        print(f'Started worker: pid={pid} log={log_str} pid_file={pid_p}')
        return 0

    try:
        lock_cm = daemon.acquire_pid_lock(pid_p) if pid_arg else nullcontext()
        with lock_cm:
            asyncio.run(
                run_worker(
                    address=args.address,
                    namespace=args.namespace,
                    task_queue=args.task_queue,
                    max_workers=args.max_workers,
                    graceful_shutdown_timeout=args.graceful_timeout,
                    reconcile_on_start=True,
                    repo_root=root,
                    db_path=db_p,
                )
            )
    except RuntimeError as exc:
        print(f'[worker] {exc}', file=sys.stderr)
        return 2
    return 0


async def _async_start(args: argparse.Namespace, *, is_resume: bool) -> int:
    client = await connect_client(args.address, namespace=args.namespace)
    wf_name = _resolve_workflow_name(args)
    if wf_name == 'TddWorkflow':
        wf_arg: Any = _build_tdd_input(args)
    elif wf_name == 'FixWorkflow':
        wf_arg = _build_fix_input(args)
    elif wf_name == 'EddWorkflow':
        wf_arg = _build_edd_input(args, is_resume=is_resume)
    elif wf_name == 'BisectWorkflow':
        from .bisect_workflow import build_bisect_input
        if is_resume:
            args.resume = True
        wf_arg = build_bisect_input(args)
    else:
        wf_arg = _build_wf_config(args)
    wf_id = args.workflow_id or _default_workflow_id(wf_name, args.config, args)
    handle = await start_workflow(
        client,
        wf_name,
        wf_arg,
        workflow_id=wf_id,
        task_queue=args.task_queue,
    )
    action = 'Resumed' if is_resume else 'Started'
    print(f'{action} workflow {wf_name!r}: id={handle.id} run_id={handle.result_run_id}')
    if args.wait:
        result = await handle.result()
        print(json.dumps(result, default=str))
        if isinstance(result, dict) and 'exit_code' in result:
            return int(result['exit_code'])
        exit_code = getattr(result, 'exit_code', None)
        if exit_code is not None:
            return int(exit_code)
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    return asyncio.run(_async_start(args, is_resume=False))


def _cmd_resume(args: argparse.Namespace) -> int:
    return asyncio.run(_async_start(args, is_resume=True))


def _resolve_active_control_target(conn: Any, wf_id: str) -> str:
    """Return the deepest running descendant workflow under *wf_id*, or *wf_id*."""
    edges = conn.execute(
        'SELECT DISTINCT parent_workflow_id, workflow_id '
        'FROM units WHERE parent_workflow_id != ""'
    ).fetchall()
    children_map: dict[str, list[str]] = {}
    for row in edges:
        pw = str(row['parent_workflow_id'] or '')
        cw = str(row['workflow_id'] or '')
        if pw and cw and pw != cw:
            children_map.setdefault(pw, []).append(cw)

    depth_by_wf: dict[str, int] = {wf_id: 0}
    queue: list[str] = [wf_id]
    idx = 0
    while idx < len(queue):
        cur = queue[idx]
        idx += 1
        cur_depth = depth_by_wf[cur]
        for child in children_map.get(cur, ()):
            if child not in depth_by_wf:
                depth_by_wf[child] = cur_depth + 1
                queue.append(child)

    descendants = [w for w, d in depth_by_wf.items() if d > 0]
    if not descendants:
        return wf_id

    ph = ','.join('?' for _ in descendants)
    running_rows = conn.execute(
        f'SELECT workflow_id, MAX(id) AS max_id FROM units '
        f'WHERE status = "running" AND workflow_id IN ({ph}) '
        f'GROUP BY workflow_id',
        descendants,
    ).fetchall()
    if not running_rows:
        return wf_id

    best = max(
        running_rows,
        key=lambda r: (depth_by_wf.get(str(r['workflow_id']), 0), int(r['max_id'] or 0)),
    )
    return str(best['workflow_id'])


def _record_control_signal(
    db_path: Path | None,
    wf_id: str,
    *,
    action: str,
    reason: str = '',
) -> None:
    """Persist stop/abort control signal as a ``stop.requested`` event and unit."""
    try:
        from alcorpora.verify import log
        from edd import events, store
    except ImportError:
        return
    resolved = db_path.resolve() if db_path is not None else store.default_db_path()
    if not resolved.is_file():
        return
    unit_key = f'control:{action}:{wf_id}:{int(time.time() * 1000)}'
    ts = log.now_str()
    try:
        with store.Store(resolved) as s:
            unit_wf_id = _resolve_active_control_target(s.conn, wf_id)
            row = s.conn.execute(
                'SELECT corpus, stage, parent_workflow_id, parent_unit_key '
                'FROM units WHERE workflow_id = ? '
                'ORDER BY id DESC LIMIT 1',
                (unit_wf_id,),
            ).fetchone()
            if row is None and unit_wf_id != wf_id:
                row = s.conn.execute(
                    'SELECT corpus, stage, parent_workflow_id, parent_unit_key '
                    'FROM units WHERE workflow_id = ? '
                    'ORDER BY id DESC LIMIT 1',
                    (wf_id,),
                ).fetchone()
            corpus = str(row['corpus'] or '') if row is not None else ''
            stage = str(row['stage'] or '') if row is not None else ''
            pwid = str(row['parent_workflow_id'] or '') if row is not None else ''
            puk = str(row['parent_unit_key'] or '') if row is not None else ''
            sink = events.EventSink(store=s, workflow_id=wf_id, unit_key=unit_key)
            events.emit_stop_requested(
                sink, reason=reason, target=wf_id, extra={'action': action},
            )
            s.units.start(
                unit_key,
                workflow_id=unit_wf_id,
                parent_workflow_id=pwid,
                parent_unit_key=puk,
                corpus=corpus,
                stage=stage,
                kind='control_signal',
                started=ts,
            )
            s.units.finish(
                unit_key,
                status='completed',
                outcome='ok',
                result={'action': action, 'reason': reason, 'target': wf_id},
                parent_workflow_id=pwid,
                parent_unit_key=puk,
                corpus=corpus,
                stage=stage,
                finished=ts,
            )
    except Exception:
        pass


async def _async_signal(args: argparse.Namespace, *, abort: bool) -> int:
    client = await connect_client(args.address, namespace=args.namespace)
    targets: list[str] = []
    if args.workflow_id:
        targets.append(args.workflow_id)
    elif args.all:
        targets.extend(await list_running_workflows(client, task_queue=args.task_queue))
    else:
        targets.extend(await list_running_workflows(client, task_queue=args.task_queue))
        if not targets:
            print('No running workflows found.', file=sys.stderr)
            return 1
        if len(targets) > 1:
            print(
                f'Multiple running workflows found ({", ".join(targets)}); '
                'specify --workflow-id or --all.',
                file=sys.stderr,
            )
            return 2

    if not targets:
        print('No running workflows found.', file=sys.stderr)
        return 1

    raw_db = getattr(args, 'db', None)
    db_path = Path(raw_db).resolve() if raw_db else None
    for wf_id in targets:
        if abort:
            await signal_abort(client, wf_id, reason=args.reason)
            _record_control_signal(db_path, wf_id, action='abort', reason=args.reason)
            print(f'Sent abort to {wf_id}')
        else:
            await signal_stop(client, wf_id, reason=args.reason)
            _record_control_signal(db_path, wf_id, action='stop', reason=args.reason)
            print(f'Sent request_stop to {wf_id}')
    return 0


def _cmd_stop(args: argparse.Namespace) -> int:
    return asyncio.run(_async_signal(args, abort=False))


def _cmd_abort(args: argparse.Namespace) -> int:
    return asyncio.run(_async_signal(args, abort=True))


def _add_conn_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument('--address', default=DEFAULT_ADDRESS,
                        help=f'Temporal server address (default: {DEFAULT_ADDRESS})')
    parser.add_argument('--namespace', default=DEFAULT_NAMESPACE,
                        help=f'Temporal namespace (default: {DEFAULT_NAMESPACE})')
    parser.add_argument('--task-queue', default=DEFAULT_TASK_QUEUE,
                        help=f'Temporal task queue (default: {DEFAULT_TASK_QUEUE})')


def _add_workflow_run_args(parser: argparse.ArgumentParser) -> None:
    _add_conn_args(parser)
    parser.add_argument('target', nargs='?', default=None,
                        help='Workflow shorthand: tdd | fix | edd | bisect')
    parser.add_argument('--workflow', default='EddWorkflow',
                        help='Workflow type name (default: EddWorkflow)')
    parser.add_argument('--workflow-id', default=None,
                        help='Explicit Temporal workflow ID')
    parser.add_argument('-c', '--config', default=None,
                        help='Corpus config JSON path')
    parser.add_argument('--repo-root', default=str(Path(__file__).resolve().parents[2]),
                        help='Repository root (default: checkout containing this CLI)')
    parser.add_argument('--db', default=None,
                        help='SQLite state.db path')
    parser.add_argument('--corpus', default='',
                        help='Explicit corpus name')
    parser.add_argument('--stage', default='',
                        help='Explicit stage name (convert | build | runtime) for standalone runs')
    parser.add_argument('--mode', default='debug',
                        help='Build mode (default: debug)')
    parser.add_argument('--strategy', default='overwrite',
                        help='Build strategy (default: overwrite)')
    parser.add_argument('--agent', default='',
                        help='Agent profile name')
    parser.add_argument('--dry-run', action='store_true',
                        help='Dry-run mode')
    parser.add_argument('--fix', action='store_true',
                        help='Enable automatic fix loop')
    parser.add_argument('--keep-going', action='store_true',
                        help='Continue past failing stems')
    parser.add_argument('--advance', type=int, default=None,
                        help='Maximum number of stems to advance')
    parser.add_argument('--action', choices=['resume', 'reset', 'retry', 'allcpp'],
                        default='resume',
                        help='Initial EDD state action (default: resume)')
    parser.add_argument('--fresh', action='store_true',
                        help='Wipe target directory before starting (EDD)')
    parser.add_argument('--sweep-benchmark', action='store_true',
                        help='Also run benchmark during Phase 2 all-C++ sweep (EDD)')
    parser.add_argument('--runtime-mode', choices=['bisect', 'stem'], default='bisect',
                        help='Phase 3 runtime verification strategy: bisect or stem (default: bisect)')
    parser.add_argument('--max-iter', type=int, default=10,
                        help='Maximum loop iterations')
    parser.add_argument('--max-iterations', type=int, default=None,
                        help='Maximum loop iterations (alias for --max-iter, TDD)')
    parser.add_argument('-j', '--jobs', type=int, default=16,
                        help='Parallel jobs for verification (default: 16)')
    parser.add_argument('--verify-timeout', type=float, default=3600.0,
                        help='Verification activity timeout in seconds')
    parser.add_argument('--agent-timeout', type=float, default=7200.0,
                        help='Agent activity timeout in seconds')
    parser.add_argument('--entry', default=None,
                        help='Focus todo entry ID (TDD)')
    parser.add_argument('--key', default='',
                        help='Failing stem key, e.g. sub/foo.f90 (Fix)')
    parser.add_argument('--stem', default='',
                        help='Failing stem name (Fix)')
    parser.add_argument('--baseline', action='store_true',
                        help='Baseline build failure mode (Fix)')
    parser.add_argument('--fail-status', default='',
                        help='Failure status, e.g. DIFF / BUILD_FAIL / F2C_FAIL (Fix)')
    parser.add_argument('--fail-details', default='',
                        help='Failure summary details (Fix)')
    parser.add_argument('--log-path', default='',
                        help='Path to failing build/bench log (Fix)')
    parser.add_argument('--fix-round', type=int, default=1,
                        help='Fix round index for idempotency keys (Fix)')
    parser.add_argument('--max-verify-retries', type=int, default=3,
                        help='Maximum extract_loop verify retries (Fix)')
    parser.add_argument('--max-fix-attempts', type=int, default=None,
                        help='Maximum outer fix attempts per stem (default from edd.max_fix_attempts)')
    parser.add_argument('--supervisor-hint', default='',
                        help='Optional Supervisor localization guidance prepended to Fix/TDD agent prompts')
    from .bisect_workflow import register_bisect_cli
    register_bisect_cli(parser)
    parser.add_argument('--wf-lang', choices=('zh', 'en'), default=None,
                        help='Workflow ID language: zh (default) or en (env: ALFORCE_WF_ID_LANG)')
    parser.add_argument('--wait', action='store_true',
                        help='Wait for workflow completion and print result')


def register_orch_subcommands(subparsers: Any) -> None:
    """Register ``server``, ``worker``, ``run``, ``stop``, ``abort``, ``resume``."""
    from edd import supervisor_api

    # server up|down|status
    p_srv = subparsers.add_parser('server', help='Manage ALForce background stack (temporal, worker, monitor, mcp)')
    srv_sub = p_srv.add_subparsers(dest='server_cmd', required=True)

    p_up = srv_sub.add_parser('up', help='Start Temporal server, worker, monitor, and streamable-http MCP')
    p_up.add_argument('--address', default=DEFAULT_ADDRESS)
    p_up.add_argument('--namespace', default=DEFAULT_NAMESPACE)
    p_up.add_argument('--task-queue', default=DEFAULT_TASK_QUEUE)
    p_up.add_argument('--ui-port', type=int, default=DEFAULT_UI_PORT)
    p_up.add_argument('--db-filename', default=None,
                      help='Path to temporal.db (default: <repo>/.alforce/temporal.db)')
    p_up.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_up.add_argument('--repo-root', default=None)
    p_up.add_argument('--temporal-bin', default=None)
    p_up.add_argument('--wait-timeout', type=float, default=20.0)
    p_up.add_argument('--mcp-host', default=supervisor_api.DEFAULT_MCP_HOST)
    p_up.add_argument('--mcp-port', type=int, default=supervisor_api.DEFAULT_MCP_PORT)
    p_up.add_argument('--mcp-path', default=supervisor_api.DEFAULT_MCP_PATH)
    p_up.add_argument('--skip-preflight', action='store_true')
    p_up.add_argument('--json', action='store_true')
    p_up.set_defaults(func=_cmd_server_up)

    p_down = srv_sub.add_parser('down', help='Stop MCP, monitor, worker, and Temporal server')
    p_down.add_argument('--address', default=DEFAULT_ADDRESS)
    p_down.add_argument('--namespace', default=DEFAULT_NAMESPACE)
    p_down.add_argument('--task-queue', default=DEFAULT_TASK_QUEUE)
    p_down.add_argument('--repo-root', default=None)
    p_down.add_argument('--timeout', type=float, default=10.0)
    p_down.add_argument('--force', action='store_true',
                        help='Stop stack even if workflows are running')
    p_down.add_argument('--json', action='store_true')
    p_down.set_defaults(func=_cmd_server_down)

    p_st = srv_sub.add_parser('status', help='Check Temporal, worker, monitor, and MCP status')
    p_st.add_argument('--address', default=DEFAULT_ADDRESS)
    p_st.add_argument('--repo-root', default=None)
    p_st.add_argument('--mcp-host', default=supervisor_api.DEFAULT_MCP_HOST)
    p_st.add_argument('--mcp-port', type=int, default=supervisor_api.DEFAULT_MCP_PORT)
    p_st.add_argument('--mcp-path', default=supervisor_api.DEFAULT_MCP_PATH)
    p_st.add_argument('--json', action='store_true')
    p_st.set_defaults(func=_cmd_server_status)

    # worker
    p_wrk = subparsers.add_parser('worker', help='Run ALForce Temporal worker')
    _add_conn_args(p_wrk)
    p_wrk.add_argument('--max-workers', type=int, default=8,
                       help='ThreadPoolExecutor worker count (default: 8)')
    p_wrk.add_argument('--graceful-timeout', type=float, default=3600.0,
                       help='Graceful shutdown timeout in seconds')
    p_wrk.add_argument('--skip-preflight', action='store_true',
                       help='Skip startup invariant & store preflight checks')
    p_wrk.add_argument('--daemon', action='store_true',
                       help='Detach worker into its own session/cgroup and return')
    p_wrk.add_argument('--log-file', default=None,
                       help='Daemon log path (default: <repo>/.alforce/worker.log)')
    p_wrk.add_argument('--pid-file', default=None,
                       help='PID lock file (default: <repo>/.alforce/worker.pid when --daemon)')
    p_wrk.add_argument('--repo-root', default=None,
                       help='Repository root containing .alforce/ and scripts_v2/')
    p_wrk.add_argument('--db', default=None,
                       help='SQLite state.db path')
    p_wrk.set_defaults(func=_cmd_worker)

    # run
    p_run = subparsers.add_parser('run', help='Start an ALForce Temporal workflow')
    _add_workflow_run_args(p_run)
    p_run.set_defaults(func=_cmd_run)

    # resume
    p_res = subparsers.add_parser('resume', help='Resume an ALForce Temporal workflow')
    _add_workflow_run_args(p_res)
    p_res.set_defaults(func=_cmd_resume)

    # stop
    p_stop = subparsers.add_parser('stop', help='Cooperatively pause a workflow at unit boundary')
    _add_conn_args(p_stop)
    p_stop.add_argument('--db', default=None, help='SQLite state.db path')
    p_stop.add_argument('workflow_id', nargs='?', default=None, help='Workflow ID')
    p_stop.add_argument('--reason', default='', help='Optional stop reason')
    p_stop.add_argument('--all', action='store_true', help='Stop all running workflows')
    p_stop.set_defaults(func=_cmd_stop)

    # abort
    p_abort = subparsers.add_parser('abort', help='Abort a workflow and cancel its active unit')
    _add_conn_args(p_abort)
    p_abort.add_argument('--db', default=None, help='SQLite state.db path')
    p_abort.add_argument('workflow_id', nargs='?', default=None, help='Workflow ID')
    p_abort.add_argument('--reason', default='', help='Optional abort reason')
    p_abort.add_argument('--all', action='store_true', help='Abort all running workflows')
    p_abort.set_defaults(func=_cmd_abort)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog='alforce-orch', description='ALForce Temporal orchestration CLI')
    sub = ap.add_subparsers(dest='cmd', required=True)
    register_orch_subcommands(sub)
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return int(args.func(args))


if __name__ == '__main__':
    sys.exit(main())
