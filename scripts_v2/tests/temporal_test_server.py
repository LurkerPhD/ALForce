"""Isolated Temporal test server whose lifetime follows its owning test process."""
from __future__ import annotations

import json
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def temporal_test_server(base: Path, address: str, ui_port: int):
    guardian = subprocess.Popen(
        [sys.executable, __file__, str(base), address, str(ui_port)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        start_new_session=True,
    )
    try:
        assert guardian.stdout is not None
        ready = guardian.stdout.readline()
        if not ready or not json.loads(ready).get('ready'):
            raise RuntimeError('Temporal test server guardian failed to start')
        yield address
    finally:
        if guardian.stdin:
            guardian.stdin.close()
        guardian.wait(timeout=40)
        if guardian.stdout:
            guardian.stdout.close()


def _serve(base: Path, address: str, ui_port: int):
    import shutil

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from orch.client import server_down, server_up

    base.mkdir(parents=True, exist_ok=True)
    pid_path = base / 'temporal.pid.json'
    try:
        server_up(
            repo_root=base, db_path=base / 'temporal.db', address=address,
            ui_port=ui_port, pid_path=pid_path, log_path=base / 'temporal.log',
            wait_timeout=25.0,
        )
        print(json.dumps({'ready': True}), flush=True)
        # This pipe is owned only by pytest. SIGKILL closes it even though pytest's
        # fixture finalizers cannot run; the guardian then shuts down its server.
        sys.stdin.read()
    finally:
        server_down(repo_root=base, pid_path=pid_path, timeout=10.0)
        shutil.rmtree(base, ignore_errors=True)


if __name__ == '__main__':
    _serve(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]))
