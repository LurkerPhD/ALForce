"""Unit tests for detached daemon launcher, PID locks, and process audit."""

from __future__ import annotations

import os
import signal
import sys
from pathlib import Path

import pytest

_SCRIPTS_V2 = Path(__file__).resolve().parents[1]
if str(_SCRIPTS_V2) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_V2))

from orch import daemon  # noqa: E402


def test_spawn_detached_creates_independent_session_and_prevents_duplicates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv('ALFORCE_NO_SYSTEMD_SCOPE', '1')
    pid_path = tmp_path / 'worker.pid'
    log_path = tmp_path / 'worker.log'
    script = (
        'import sys, time\n'
        f'sys.path.insert(0, {str(_SCRIPTS_V2)!r})\n'
        'from pathlib import Path\n'
        'from orch import daemon\n'
        f'with daemon.acquire_pid_lock(Path({str(pid_path)!r})):\n'
        '    time.sleep(30)\n'
    )
    pid = -1
    try:
        pid, _ = daemon.spawn_detached(
            [sys.executable, '-c', script],
            cwd=tmp_path,
            log_path=log_path,
            pid_path=pid_path,
            startup_wait_s=5.0,
        )
        assert pid > 0
        assert daemon.read_live_pid(pid_path) == pid
        assert os.getsid(pid) == pid
        assert os.getpgid(pid) == pid
        with pytest.raises(RuntimeError, match='already running'):
            daemon.spawn_detached(
                [sys.executable, '-c', 'import time; time.sleep(10)'],
                cwd=tmp_path,
                log_path=log_path,
                pid_path=pid_path,
                startup_wait_s=1.0,
            )
    finally:
        if pid > 0 and daemon.pid_is_alive(pid):
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                os.waitpid(pid, 0)
            except OSError:
                pass


def test_inspect_daemons_detects_attached_duplicate_and_missing_daemons() -> None:
    clean_ps = (
        '  2177     1  2177  2177 ?        systemd  /usr/lib/systemd/systemd --user\n'
        ' 13957  2177 13957 13957 ?        temporal /home/u/.local/bin/temporal server start-dev --db-filename /repo/.alforce/temporal.db\n'
        '178378  2177 178378 178378 ?     python3  python3 -u scripts_v2/alforce_cli.py worker\n'
        '179136  2177 179136 179136 ?     python3  python3 -u scripts_v2/alforce_cli.py monitor\n'
        '179137  2177 179137 179137 ?     python3  python3 -u scripts_v2/alforce_cli.py mcp\n'
    )
    clean = daemon.inspect_daemons(clean_ps, repo_root=Path('/repo'))
    assert clean['warnings'] == []
    assert len(clean['temporal']) == 1 and clean['temporal'][0]['detached'] is True
    assert len(clean['worker']) == 1 and clean['worker'][0]['detached'] is True
    assert len(clean['monitor']) == 1 and clean['monitor'][0]['detached'] is True
    assert len(clean['mcp']) == 1 and clean['mcp'][0]['detached'] is True

    bad_ps = (
        '  2177     1  2177  2177 ?        systemd  /usr/lib/systemd/systemd --user\n'
        ' 15998 11911 15998 15998 ?        codex    codex app-server\n'
        '178378  2177 178378 178378 ?     python3  python3 -u scripts_v2/alforce_cli.py worker\n'
        '178399 15998 178399 178399 pts/2 python3  python3 -u scripts_v2/alforce_cli.py worker\n'
        '178303 15998 178303 178303 ?     python3  python3 scripts_v2/alforce_cli.py run edd --config c.json --wait\n'
    )
    bad = daemon.inspect_daemons(bad_ps, repo_root=Path('/repo'))
    joined = '\n'.join(bad['warnings'])
    assert 'no temporal server running' in joined
    assert 'multiple workers running: 178378, 178399' in joined
    assert 'worker pid=178399 is attached (ppid=15998, tty=pts/2)' in joined
    assert 'no monitor running' in joined
    assert 'no mcp server running' in joined
    assert 'foreground run --wait client pid=178303 attached to ppid=15998' in joined


def test_stop_pid_file_stops_detached_process_and_cleans_pidfile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv('ALFORCE_NO_SYSTEMD_SCOPE', '1')
    pid_file = tmp_path / 'stop.pid'
    log_file = tmp_path / 'stop.log'
    script = (
        'from pathlib import Path\n'
        'import sys, time\n'
        f'sys.path.insert(0, {str(_SCRIPTS_V2)!r})\n'
        'from orch import daemon\n'
        f'with daemon.acquire_pid_lock(Path({str(pid_file)!r})):\n'
        '    time.sleep(30)\n'
    )
    pid, _ = daemon.spawn_detached(
        [sys.executable, '-c', script],
        cwd=tmp_path,
        log_path=log_file,
        pid_path=pid_file,
        startup_wait_s=3.0,
    )
    assert daemon.pid_is_alive(pid)
    assert daemon.stop_pid_file(pid_file, timeout=3.0) is True
    assert not daemon.pid_is_alive(pid)
    assert not pid_file.exists()
    assert daemon.stop_pid_file(pid_file, timeout=0.2) is False


def test_ensure_db_initialized_stamps_history_base_only_for_fresh_db(
    tmp_path: Path,
) -> None:
    import subprocess

    from edd.store import Store
    from orch import cli as orch_cli
    from orch.unit import reconcile_crash
    from util.git_utils import git_head

    repo = tmp_path / 'repo'
    repo.mkdir()
    subprocess.run(['git', 'init'], cwd=repo, check=True, capture_output=True)
    subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=repo, check=True)
    subprocess.run(['git', 'config', 'user.email', 't@example.com'], cwd=repo, check=True)

    (repo / 'a.txt').write_text('one\n', encoding='utf-8')
    subprocess.run(['git', 'add', 'a.txt'], cwd=repo, check=True)
    subprocess.run(
        ['git', 'commit', '-m', 'old work\n\nALForce-Unit: old:unit:1'],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    head1 = git_head(repo)
    db_path = repo / '.alforce' / 'state.db'

    orch_cli._ensure_db_initialized(repo, db_path)
    assert db_path.is_file()
    with Store(db_path) as db:
        assert db.meta.get('history_base') == head1

    res1 = reconcile_crash(repo, db_path)
    assert res1['backfilled_units'] == []

    (repo / 'b.txt').write_text('two\n', encoding='utf-8')
    subprocess.run(['git', 'add', 'b.txt'], cwd=repo, check=True)
    subprocess.run(
        ['git', 'commit', '-m', 'new work\n\nALForce-Unit: new:unit:2'],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    orch_cli._ensure_db_initialized(repo, db_path)
    with Store(db_path) as db:
        assert db.meta.get('history_base') == head1

    res2 = reconcile_crash(repo, db_path)
    assert res2['backfilled_units'] == ['new:unit:2']

    non_git = tmp_path / 'non_git'
    non_git.mkdir()
    non_git_db = non_git / '.alforce' / 'state.db'
    orch_cli._ensure_db_initialized(non_git, non_git_db)
    assert not non_git_db.exists()


def test_systemd_scope_prefix_sets_oom_policy_continue_when_supported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import shutil
    import subprocess

    bus = tmp_path / 'bus'
    bus.touch()
    monkeypatch.delenv('ALFORCE_NO_SYSTEMD_SCOPE', raising=False)
    monkeypatch.setenv('XDG_RUNTIME_DIR', str(tmp_path))
    monkeypatch.setattr(daemon, '_SYSTEMD_OK_CACHE', None)
    monkeypatch.setattr(daemon, '_SYSTEMD_OOM_CONTINUE_CACHE', None)
    monkeypatch.setattr(shutil, 'which', lambda name: '/usr/bin/systemd-run')

    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, 'run', fake_run)
    assert daemon._systemd_scope_prefix('alforce-worker') == [
        'systemd-run',
        '--user',
        '--scope',
        '--quiet',
        '-p',
        'OOMPolicy=continue',
        '--unit=alforce-worker',
    ]
    assert calls == [
        [
            'systemd-run',
            '--user',
            '--scope',
            '--quiet',
            '-p',
            'OOMPolicy=continue',
            'true',
        ]
    ]


def test_systemd_scope_prefix_falls_back_when_oom_policy_unsupported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import shutil
    import subprocess

    bus = tmp_path / 'bus'
    bus.touch()
    monkeypatch.delenv('ALFORCE_NO_SYSTEMD_SCOPE', raising=False)
    monkeypatch.setenv('XDG_RUNTIME_DIR', str(tmp_path))
    monkeypatch.setattr(daemon, '_SYSTEMD_OK_CACHE', None)
    monkeypatch.setattr(daemon, '_SYSTEMD_OOM_CONTINUE_CACHE', None)
    monkeypatch.setattr(shutil, 'which', lambda name: '/usr/bin/systemd-run')

    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append(list(cmd))
        rc = 1 if 'OOMPolicy=continue' in cmd else 0
        return subprocess.CompletedProcess(cmd, rc)

    monkeypatch.setattr(subprocess, 'run', fake_run)
    assert daemon._systemd_scope_prefix() == [
        'systemd-run',
        '--user',
        '--scope',
        '--quiet',
    ]
    assert len(calls) == 2

