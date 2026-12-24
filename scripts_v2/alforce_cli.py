#!/usr/bin/env python3
"""scripts_v2/alforce_cli.py — ALForce orchestration and domain-store CLI.

Named ``alforce_cli.py`` rather than ``alforce.py`` because ``scripts_v2/`` is
placed on ``sys.path`` ahead of ``src/``, where ``alforce/`` is the transpiler
package.

Subcommands (extensible for P2b/P3+):
  db check    Verify SQLite integrity, foreign keys, and schema version
  status      Print a one-shot status snapshot (text or --json) from state.db
  watch       Run the Rich Live read-only dashboard against state.db
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from edd import store, watch  # noqa: E402


def _open_store(db_arg: str | None) -> store.Store:
    return store.Store(Path(db_arg)) if db_arg else store.Store()


def _cmd_db_init(args: argparse.Namespace) -> int:
    """Start a new history without importing prior runs as crashed units."""
    from git_utils import git_head
    from edd.config import PROJECT_ROOT

    root = Path(args.repo_root).resolve() if args.repo_root else PROJECT_ROOT
    path = Path(args.db).resolve() if args.db else store.db_path_for_repo(root)
    head = git_head(root)
    if not head or head == 'HEAD':
        print('Cannot initialize without a committed repository HEAD', file=sys.stderr)
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.touch(exist_ok=False)
    except FileExistsError:
        print(f'Refusing to overwrite {path}', file=sys.stderr)
        return 1
    with store.Store(path) as db:
        db.meta.set('history_base', head)
    print(f'Initialized {path} at {head}')
    return 0


def _cmd_db_check(args: argparse.Namespace) -> int:
    with _open_store(args.db) as s:
        issues = s.check()
    if issues:
        for issue in issues:
            print(f'FAIL: {issue}', file=sys.stderr)
        return 1
    print('OK')
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    return watch.run_status(
        db_path=args.db,
        corpus=args.corpus,
        as_json=bool(args.as_json),
    )


def _cmd_watch(args: argparse.Namespace) -> int:
    return watch.run_watch(
        db_path=args.db,
        corpus=args.corpus,
        interval=float(args.interval),
        lang=str(getattr(args, 'lang', 'zh')),
    )


def _cmd_monitor(args: argparse.Namespace) -> int:
    from contextlib import nullcontext
    from edd import config, monitor
    from orch import daemon

    root = Path(args.repo_root).resolve() if args.repo_root else config.PROJECT_ROOT
    db_p = Path(args.db).resolve() if args.db else None
    alforce_dir = root / '.alforce'
    pid_arg = getattr(args, 'pid_file', None)
    pid_p = Path(pid_arg).resolve() if pid_arg else (alforce_dir / 'monitor.pid')
    log_arg = getattr(args, 'log_file', None)
    log_p = Path(log_arg).resolve() if log_arg else (alforce_dir / 'monitor.log')

    if getattr(args, 'daemon', False):
        child_cmd = [
            sys.executable,
            '-u',
            str(Path(__file__).resolve()),
            'monitor',
            '--interval',
            str(args.interval),
            '--productivity-interval',
            str(args.productivity_interval),
            '--address',
            str(args.address),
            '--mcp-host',
            str(args.mcp_host),
            '--mcp-port',
            str(args.mcp_port),
            '--repo-root',
            str(root),
            '--pid-file',
            str(pid_p),
        ]
        if db_p is not None:
            child_cmd.extend(['--db', str(db_p)])
        if args.once:
            child_cmd.append('--once')
        try:
            pid, log_str = daemon.spawn_detached(
                child_cmd,
                cwd=root,
                log_path=log_p,
                pid_path=pid_p,
            )
        except RuntimeError as exc:
            print(f'[monitor daemon] {exc}', file=sys.stderr)
            return 2
        print(f'Started monitor: pid={pid} log={log_str} pid_file={pid_p}')
        return 0

    try:
        lock_cm = daemon.acquire_pid_lock(pid_p) if pid_arg else nullcontext()
        with lock_cm:
            return monitor.run_monitor(
                root,
                db_path=db_p,
                address=args.address,
                interval_s=float(args.interval),
                productivity_interval_s=float(args.productivity_interval),
                once=bool(args.once),
                mcp_host=args.mcp_host,
                mcp_port=int(args.mcp_port),
            )
    except RuntimeError as exc:
        print(f'[monitor] {exc}', file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


def _cmd_mcp(args: argparse.Namespace) -> int:
    import time
    from contextlib import nullcontext
    from edd import config, mcp_server
    from orch import client as orch_client, daemon

    root = Path(args.repo_root).resolve() if args.repo_root else config.PROJECT_ROOT
    db_p = Path(args.db).resolve() if args.db else None
    alforce_dir = root / '.alforce'
    pid_arg = getattr(args, 'pid_file', None)
    pid_p = Path(pid_arg).resolve() if pid_arg else (alforce_dir / 'mcp.pid')
    log_arg = getattr(args, 'log_file', None)
    log_p = Path(log_arg).resolve() if log_arg else (alforce_dir / 'mcp.log')

    if getattr(args, 'daemon', False):
        endpoint = f'{args.host}:{int(args.port)}'
        child_cmd = [
            sys.executable,
            '-u',
            str(Path(__file__).resolve()),
            'mcp',
            '--host',
            str(args.host),
            '--port',
            str(args.port),
            '--path',
            str(args.path),
            '--address',
            str(args.address),
            '--repo-root',
            str(root),
            '--pid-file',
            str(pid_p),
        ]
        if db_p is not None:
            child_cmd.extend(['--db', str(db_p)])
        try:
            pid, log_str = daemon.spawn_detached(
                child_cmd,
                cwd=root,
                log_path=log_p,
                pid_path=pid_p,
                startup_wait_s=0.5,
            )
        except RuntimeError as exc:
            print(f'[mcp daemon] {exc}', file=sys.stderr)
            return 2

        deadline = time.monotonic() + 5.0
        ready = False
        while time.monotonic() < deadline:
            if not daemon.pid_is_alive(pid):
                print(f'[mcp daemon] exited early (see {log_str})', file=sys.stderr)
                return 2
            if orch_client.is_port_open(endpoint, timeout=0.2):
                ready = True
                break
            time.sleep(0.1)
        if not ready:
            daemon.stop_pid_file(pid_p, timeout=2.0)
            print(
                f'[mcp daemon] failed to listen on {endpoint} within 5s (see {log_str})',
                file=sys.stderr,
            )
            return 2
        print(
            f'Started mcp: pid={pid} '
            f'url=http://{endpoint}{args.path} log={log_str} pid_file={pid_p}'
        )
        return 0

    try:
        lock_cm = daemon.acquire_pid_lock(pid_p) if pid_arg else nullcontext()
        with lock_cm:
            return mcp_server.run_mcp_server(
                root=root,
                db_path=db_p,
                address=args.address,
                host=args.host,
                port=int(args.port),
                path=args.path,
            )
    except RuntimeError as exc:
        print(f'[mcp] {exc}', file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


def _cmd_wait_event(args: argparse.Namespace) -> int:
    import json
    from edd import config, wait_event

    db_p = (
        Path(args.db).resolve()
        if args.db
        else store.db_path_for_repo(config.PROJECT_ROOT)
    )
    ev = wait_event.wait_for_event(
        db_p,
        workflow_id=args.workflow_id or None,
        corpus=args.corpus or None,
        since_unit_id=args.since_unit_id,
        since_alert_id=args.since_alert_id,
        poll_interval=float(args.poll_interval),
        max_wait=float(args.max_wait),
    )
    if ev is None:
        print(json.dumps({'event': 'timeout', 'max_wait': float(args.max_wait)}))
        return 124
    print(json.dumps(ev, ensure_ascii=False))
    return 0


def _cmd_supervise(args: argparse.Namespace) -> int:
    from edd import config, webprogress
    rows = webprogress.discover_supervise_corpora(
        config.PROJECT_ROOT,
        db_path=args.db,
    )
    for row in rows:
        lines_str = '' if row['lines'] is None else str(row['lines'])
        print(f"{row['name']}|{row['target_dir']}|{lines_str}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog='alforce',
        description='ALForce harness CLI',
    )
    sub = ap.add_subparsers(dest='cmd', required=True)

    p_db = sub.add_parser('db', help='SQLite domain store maintenance')
    db_sub = p_db.add_subparsers(dest='db_cmd', required=True)

    p_init = db_sub.add_parser('init', help='Create an empty store anchored at current HEAD')
    p_init.add_argument('--repo-root', help='Git checkout owning the new store')
    p_init.add_argument('--db', help='Path to new SQLite state.db')
    p_init.set_defaults(func=_cmd_db_init)

    p_chk = db_sub.add_parser('check', help='Verify SQLite store integrity')
    p_chk.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_chk.set_defaults(func=_cmd_db_check)

    p_st = sub.add_parser('status', help='Print a one-shot status snapshot from state.db')
    p_st.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_st.add_argument('--corpus', default=None, help='Filter stem summary to one corpus')
    p_st.add_argument('--json', dest='as_json', action='store_true',
                      help='Emit machine-readable JSON snapshot')
    p_st.set_defaults(func=_cmd_status)

    p_wt = sub.add_parser('watch', help='Live read-only Textual dashboard for state.db')
    p_wt.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_wt.add_argument('--corpus', default=None, help='Filter stem summary to one corpus')
    p_wt.add_argument('--interval', type=float, default=1.0,
                      help='Refresh interval in seconds (default: 1.0)')
    p_wt.add_argument('--lang', choices=('zh', 'en'), default='zh',
                      help='Initial dashboard language (toggle live with l key)')
    p_wt.set_defaults(func=_cmd_watch)

    from edd import supervisor_api
    from orch.signals import DEFAULT_ADDRESS

    p_mon = sub.add_parser('monitor', help='Deterministic monitor daemon writing alerts to state.db')
    p_mon.add_argument('--interval', type=float, default=30.0,
                       help='Sweep interval in seconds (default: 30.0)')
    p_mon.add_argument('--productivity-interval', type=float, default=300.0,
                       help='Productivity check interval in seconds (default: 300.0)')
    p_mon.add_argument('--once', action='store_true', help='Run one inspection sweep and exit')
    p_mon.add_argument('--daemon', action='store_true',
                       help='Detach monitor into its own session/cgroup')
    p_mon.add_argument('--address', default=DEFAULT_ADDRESS, help='Temporal server address')
    p_mon.add_argument('--mcp-host', default=supervisor_api.DEFAULT_MCP_HOST)
    p_mon.add_argument('--mcp-port', type=int, default=supervisor_api.DEFAULT_MCP_PORT)
    p_mon.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_mon.add_argument('--repo-root', default=None, help='Repository root')
    p_mon.add_argument('--log-file', default=None, help='Daemon log file')
    p_mon.add_argument('--pid-file', default=None, help='PID lock file')
    p_mon.set_defaults(func=_cmd_monitor)

    p_mcp = sub.add_parser('mcp', help='Run Supervisor MCP server (streamable-http)')
    p_mcp.add_argument('--host', default=supervisor_api.DEFAULT_MCP_HOST,
                       help='HTTP bind host (default: 127.0.0.1)')
    p_mcp.add_argument('--port', type=int, default=supervisor_api.DEFAULT_MCP_PORT,
                       help='HTTP bind port (default: 7234)')
    p_mcp.add_argument('--path', default=supervisor_api.DEFAULT_MCP_PATH,
                       help='HTTP endpoint path (default: /mcp)')
    p_mcp.add_argument('--daemon', action='store_true',
                       help='Detach MCP server into its own session/cgroup')
    p_mcp.add_argument('--address', default=DEFAULT_ADDRESS, help='Temporal server address')
    p_mcp.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_mcp.add_argument('--repo-root', default=None, help='Repository root')
    p_mcp.add_argument('--log-file', default=None, help='Daemon log file')
    p_mcp.add_argument('--pid-file', default=None, help='PID lock file')
    p_mcp.set_defaults(func=_cmd_mcp)

    p_wait = sub.add_parser(
        'wait-event',
        help='Block read-only until a matching unit or alert receipt arrives in state.db',
    )
    p_wait.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_wait.add_argument('--workflow-id', default=None, help='Filter to workflow ID (or its children)')
    p_wait.add_argument('--corpus', default=None, help='Filter to corpus name')
    p_wait.add_argument('--since-unit-id', type=int, default=None, help='Starting units.id watermark')
    p_wait.add_argument('--since-alert-id', type=int, default=None, help='Starting alerts.id watermark')
    p_wait.add_argument('--poll-interval', type=float, default=2.0,
                        help='Poll interval in seconds (default: 2.0)')
    p_wait.add_argument('--max-wait', type=float, default=0.0,
                        help='Maximum wait in seconds (0 = wait indefinitely)')
    p_wait.set_defaults(func=_cmd_wait_event)

    p_sup = sub.add_parser('supervise', help='Emit supervise page corpus discovery & line counts')
    p_sup.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_sup.add_argument('--discover', action='store_true',
                       help='Print name|target_dir|lines for each corpus with progress_graph.json')
    p_sup.set_defaults(func=_cmd_supervise)

    from orch.cli import register_orch_subcommands
    register_orch_subcommands(sub)

    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return int(args.func(args))


if __name__ == '__main__':
    sys.exit(main())
