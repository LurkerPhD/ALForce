#!/usr/bin/env python3
"""scripts_v2/bisect_web.py — daemonized static server for the progress page.

Serves a target dir (default ``build_nastran``) over HTTP so the conversion
progress page (``progress.html``) can be watched in a browser while
``find_bad_apples`` or ``edd_loop`` runs.  The page polls
``progress_ckpt.json`` / ``progress_graph.json`` / ``progress_events.jsonl``
in place, so this server only needs to serve static files — no push channel
required.

The served dir (a ``build_*`` target) is git-ignored, so neither the page nor
its data artifacts touch git.

Usage::

    python3 scripts_v2/bisect_web.py [--dir DIR] [--port PORT] [--bind BIND]
        [--daemon] [--stop] [--status] [--restart] [--pidfile FILE]

Default port is 18080 (intentionally non-standard).
"""

from __future__ import annotations

import argparse
import functools
import http.server
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIR = PROJECT_ROOT / 'build_nastran'
DEFAULT_PORT = 18080
DEFAULT_BIND = '0.0.0.0'


def _pidfile(dir_path: Path, args) -> Path:
    return Path(args.pidfile) if args.pidfile else dir_path / 'bisect_web.pid'


def _read_pid(pidfile: Path) -> int | None:
    try:
        return int(pidfile.read_text().strip())
    except (OSError, ValueError):
        return None


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _serve(directory: Path, port: int, bind: str) -> None:
    handler = functools.partial(
        http.server.SimpleHTTPRequestHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer((bind, port), handler)
    print(f"[bisect_web] serving {directory} on http://{bind}:{port}/",
          flush=True)
    print(f"[bisect_web] page:   http://<host>:{port}/progress.html",
          flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def _daemonize(log_path: Path, pidfile: Path) -> None:
    """Double-fork into a detached daemon; log to *log_path*; write *pidfile*."""
    if os.fork() > 0:
        os._exit(0)
    os.setsid()
    if os.fork() > 0:
        os._exit(0)

    sys.stdout.flush()
    sys.stderr.flush()
    devnull = os.open(os.devnull, os.O_RDWR)
    os.dup2(devnull, sys.stdin.fileno())
    logf = log_path.open('a', encoding='utf-8', buffering=1)
    os.dup2(logf.fileno(), sys.stdout.fileno())
    os.dup2(logf.fileno(), sys.stderr.fileno())
    os.close(devnull)
    os.umask(0o022)

    pidfile.parent.mkdir(parents=True, exist_ok=True)
    pidfile.write_text(str(os.getpid()))


def cmd_stop(pidfile: Path) -> int:
    pid = _read_pid(pidfile)
    if pid is None:
        print(f"[bisect_web] not running (no pidfile at {pidfile})")
        return 1
    if not _alive(pid):
        print(f"[bisect_web] stale pidfile (pid {pid} gone) — removing")
        pidfile.unlink(missing_ok=True)
        return 0
    os.kill(pid, 15)
    for _ in range(50):
        if not _alive(pid):
            break
        time.sleep(0.1)
    pidfile.unlink(missing_ok=True)
    print(f"[bisect_web] stopped (pid {pid})")
    return 0


def cmd_status(pidfile: Path) -> int:
    pid = _read_pid(pidfile)
    if pid is None:
        print("[bisect_web] not running")
        return 1
    state = "running" if _alive(pid) else "stale pidfile (process gone)"
    print(f"[bisect_web] {state} (pid {pid})")
    return 0 if _alive(pid) else 1


def main() -> int:
    ap = argparse.ArgumentParser(description='Serve the bisect progress page')
    ap.add_argument('--dir', type=Path, default=DEFAULT_DIR,
                    help=f'serve directory (default {DEFAULT_DIR})')
    ap.add_argument('--port', type=int, default=DEFAULT_PORT,
                    help=f'port (default {DEFAULT_PORT})')
    ap.add_argument('--bind', default=DEFAULT_BIND,
                    help=f'bind address (default {DEFAULT_BIND})')
    ap.add_argument('--daemon', action='store_true',
                    help='run detached in the background')
    ap.add_argument('--stop', action='store_true', help='stop the daemon')
    ap.add_argument('--status', action='store_true', help='show daemon status')
    ap.add_argument('--restart', action='store_true',
                    help='stop then start the daemon')
    ap.add_argument('--pidfile', default=None, help='pidfile path')
    args = ap.parse_args()

    if not args.dir.is_dir():
        print(f"[bisect_web] error: {args.dir} is not a directory",
              file=sys.stderr)
        return 1

    pidfile = _pidfile(args.dir, args)
    log_path = args.dir / 'bisect_web.log'

    if args.stop or args.restart:
        cmd_stop(pidfile)
        if args.stop:
            return 0
    if args.status:
        return cmd_status(pidfile)

    if args.daemon:
        _daemonize(log_path, pidfile)
    _serve(args.dir, args.port, args.bind)
    return 0


if __name__ == '__main__':
    sys.exit(main())
