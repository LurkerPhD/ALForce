"""Tests for bisect web-progress artifacts and the daemon server."""

import json
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.modules import bisect_mods as bm  # noqa: E402
from edd.mod import NEXT, run_flow  # noqa: E402

from dummy_project import generate_dummy_project  # noqa: E402

WEB_SCRIPT = Path(__file__).resolve().parents[1] / 'bisect_web.py'


@pytest.fixture(autouse=True)
def _clean_git(monkeypatch):
    """bisect_flow starts with edd_git_critical; the synthetic flow test runs
    on a tmp_path dummy project and must not be gated by the real repo's git
    status (which may legitimately be dirty during development)."""
    from edd.modules import edd_mods
    monkeypatch.setattr(edd_mods, 'check_critical_clean', lambda root: [])
    monkeypatch.setattr(edd_mods, 'git_status_all',
                        lambda root: {'all': [], 'untracked': [],
                                      'deleted': [], 'staged': []})


def _free_port() -> int:
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


class _Args:
    all_cpp = True
    fix = False
    resume = False
    reset = False
    retry = False
    target = ['PASS']
    batches = 4
    jobs = 1
    mode = 'release'
    agent = 'dummy'
    incremental = False
    strategy = 'overwrite'
    keep_going = False
    advance = None


def test_bisect_flow_writes_web_artifacts(tmp_path):
    """A full find_bad_apples run writes graph/events/page into the target."""
    from edd import config
    from edd.context import EddContext

    root = tmp_path / 'dummy'
    n_files = 40
    generate_dummy_project(root, n_files=n_files,
                           bad_stems=['Source/f020.f90'])

    cfg = config.load_config(root / 'dummy.json')
    ctx = EddContext(cfg, _Args())
    sig = run_flow(ctx, bm.bisect_flow(ctx))

    graph_path = root / 'progress_graph.json'
    events_path = root / 'progress_events.jsonl'
    html_path = root / 'progress.html'
    assert graph_path.exists()
    assert events_path.exists()
    assert html_path.exists()

    graph = json.loads(graph_path.read_text())
    # n_files + 1: the fixture also emits the PROGRAM unit an executable
    # needs (the dummy's other units are modules and subroutines).
    assert graph['total'] == n_files + 1
    assert graph['layers']
    assert any(graph['producers'].values())  # dummy project has producers
    assert any(graph['edges'])  # consumers USE the producers

    events = [json.loads(line) for line in events_path.read_text().splitlines()
              if line.strip()]
    assert events[0]['type'] == 'init'
    types = {e['type'] for e in events}
    assert 'batch' in types and 'report' in types

    # fix=False → the bad apple falls back to Fortran instead of being
    # reported as an unhandled bad stem, so the flow ends cleanly.
    assert sig == NEXT
    fallbacks = [e for e in events if e.get('outcome') == 'fallback']
    assert fallbacks, 'expected a fallback event'
    assert fallbacks[0]['stems'] == ['Source/f020.f90']
    assert not [e for e in events if e.get('outcome') == 'bad']

    # A split event's children reference it as parent.
    splits = [e for e in events if e.get('outcome') == 'split']
    assert splits, 'expected a split event'
    children = [e for e in events
                if e['type'] == 'batch' and e.get('parent') is not None]
    assert children, 'expected parent-linked batch events'
    parent_seqs = {s['seq'] for s in splits}
    assert any(c['parent'] in parent_seqs for c in children)


def test_all_clean_fast_path_writes_checkpoint(tmp_path):
    """An --all-cpp run whose probe passes immediately (nothing to bisect)
    must still write progress_ckpt.json — the web page reads it and would
    otherwise fall back to empty clean/suspect/bad (clean 0, all yellow)."""
    from edd import config
    from edd.context import EddContext

    root = tmp_path / 'dummy'
    generate_dummy_project(root, n_files=40, bad_stems=[])  # all clean

    cfg = config.load_config(root / 'dummy.json')
    ctx = EddContext(cfg, _Args())
    sig = run_flow(ctx, bm.bisect_flow(ctx))

    assert sig == NEXT
    ckpt_path = root / 'progress_ckpt.json'
    assert ckpt_path.exists(), 'fast-path run must persist a checkpoint'
    ckpt = json.loads(ckpt_path.read_text())
    assert len(ckpt['clean']) == 41  # 40 files + the fixture's PROGRAM unit
    assert ckpt['suspect'] == []
    assert ckpt['bad'] == []


def test_web_daemon_start_status_stop(tmp_path):
    """The daemon serves static files and can be queried/stopped."""
    (tmp_path / 'index.html').write_text('hello-bisect')

    port = _free_port()
    base = [sys.executable, str(WEB_SCRIPT),
            '--dir', str(tmp_path), '--port', str(port),
            '--bind', '127.0.0.1']

    try:
        r = subprocess.run(base + ['--daemon'],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr

        # status reports running (with retry for daemon startup)
        running = False
        for _ in range(50):
            st = subprocess.run(base + ['--status'],
                                capture_output=True, text=True)
            if 'running' in st.stdout:
                running = True
                break
            time.sleep(0.1)
        assert running, 'daemon did not report running'

        # HTTP serves the file
        html = urllib.request.urlopen(
            f'http://127.0.0.1:{port}/index.html', timeout=5).read().decode()
        assert html == 'hello-bisect'
    finally:
        subprocess.run(base + ['--stop'], capture_output=True, text=True)

    st = subprocess.run(base + ['--status'], capture_output=True, text=True)
    assert 'not running' in st.stdout
