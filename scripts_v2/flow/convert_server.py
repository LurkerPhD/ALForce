#!/usr/bin/env python3
"""Pre-warmed fork-zygote server for fast Fortran-to-C++ test conversions.

Preloads ``alforce.pipeline``, all in-process step modules, and
``alforce.passes`` once while strictly single-threaded, then listens on a Unix
domain socket and ``os.fork()``s a fresh child per conversion request.  Each
child inherits the preloaded modules via copy-on-write, runs ``cli_main()``
with clean per-process state, writes its output to the requested log file, and
returns the exit code over the socket before ``os._exit(0)``.
"""
from __future__ import annotations

import argparse
import atexit
import importlib
import json
import logging
import os
import selectors
import signal
import socket
import sys
import traceback

# Match scripts_v2/run_pipeline.py sys.path setup before importing alforce.
_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
)
for _p in (os.path.join(_PROJECT_ROOT, "src"), _PROJECT_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import alforce.pipeline as _pipeline  # noqa: E402
for _mod_path, _ in _pipeline._IN_PROCESS_STEPS.values():
    importlib.import_module(_mod_path)
import alforce.passes  # noqa: E402, F401


def _recv_line(conn: socket.socket) -> bytes:
    chunks: list[bytes] = []
    while True:
        data = conn.recv(4096)
        if not data:
            break
        nl = data.find(b"\n")
        if nl >= 0:
            chunks.append(data[:nl])
            break
        chunks.append(data)
    return b"".join(chunks)


def _reap_children(children: set[int]) -> None:
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            children.clear()
            break
        if pid == 0:
            break
        children.discard(pid)


def _run_child(conn: socket.socket, srv: socket.socket, sel: selectors.BaseSelector,
               req: dict) -> None:
    try:
        sel.close()
    except Exception:
        pass
    try:
        srv.close()
    except Exception:
        pass

    rc = 1
    try:
        cwd = req.get("cwd")
        if cwd:
            os.chdir(cwd)
        log_path = req.get("log")
        if log_path:
            os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
            log_fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)
            os.dup2(log_fd, 1)
            os.dup2(log_fd, 2)
            if log_fd > 2:
                os.close(log_fd)

        argv = req.get("argv", [])
        sys.argv = ["run_pipeline.py", *argv]
        try:
            rc = int(_pipeline.cli_main() or 0)
        except SystemExit as exc:
            if exc.code is None:
                rc = 0
            elif isinstance(exc.code, int):
                rc = exc.code
            else:
                print(exc.code, file=sys.stderr)
                rc = 1
        except Exception:
            traceback.print_exc()
            rc = 1
    except Exception:
        traceback.print_exc()
        rc = 1
    finally:
        try:
            atexit._run_exitfuncs()
        except Exception:
            pass
        try:
            logging.shutdown()
        except Exception:
            pass
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        try:
            conn.sendall(f"{rc}\n".encode("ascii"))
        except OSError:
            pass
        try:
            conn.close()
        except OSError:
            pass
        os._exit(0)


def serve(sock_path: str, ready_fd: int | None = None) -> int:
    if os.path.exists(sock_path):
        os.unlink(sock_path)

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(sock_path)
    srv.listen(256)
    srv.setblocking(False)

    sel = selectors.DefaultSelector()
    sel.register(srv, selectors.EVENT_READ)

    children: set[int] = set()
    stopping = False

    def _handle_stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    if ready_fd is not None:
        try:
            os.write(ready_fd, b"OK\n")
        finally:
            os.close(ready_fd)

    try:
        while not stopping:
            _reap_children(children)
            try:
                events = sel.select(timeout=0.05)
            except InterruptedError:
                continue
            for key, _ in events:
                if key.fileobj is not srv:
                    continue
                try:
                    conn, _ = srv.accept()
                except BlockingIOError:
                    continue
                conn.setblocking(True)
                try:
                    raw = _recv_line(conn)
                    req = json.loads(raw.decode("utf-8"))
                except Exception:
                    try:
                        conn.sendall(b"1\n")
                    except OSError:
                        pass
                    conn.close()
                    continue

                pid = os.fork()
                if pid == 0:
                    _run_child(conn, srv, sel, req)
                else:
                    children.add(pid)
                    conn.close()
    finally:
        try:
            sel.close()
        except Exception:
            pass
        try:
            srv.close()
        except Exception:
            pass
        try:
            if os.path.exists(sock_path):
                os.unlink(sock_path)
        except OSError:
            pass
        for pid in list(children):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        for pid in list(children):
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Pre-warmed fork-zygote converter server")
    ap.add_argument("--socket", required=True, help="Unix domain socket path")
    ap.add_argument("--ready-fd", type=int, default=None, help="FD to signal readiness")
    args = ap.parse_args()
    return serve(args.socket, args.ready_fd)


if __name__ == "__main__":
    raise SystemExit(main())
