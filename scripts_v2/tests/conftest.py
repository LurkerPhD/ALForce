"""Shared pytest fixtures for scripts_v2 tests.

Fixture data that must not be committed lives under fixtures/ (gitignored);
most tests build their data in tmp_path instead and only borrow small
static samples from fixtures/.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FIXTURES = Path(__file__).resolve().parent / 'fixtures'


@pytest.fixture
def fake_args():
    """Minimal argparse-style args object for flow modules."""
    class Args:
        agent = None
        max_iterations = 100
        max_entry_attempts = 3
        jobs = 4
        strategy = 'overwrite'
        keep_going = False
        fix = False
        advance = None
        mode = 'debug'
        resume = False
        retry = False
        reset = False
        suspect = None
        entry = None
        batches = 4
    return Args()


@pytest.fixture
def tmp_project(tmp_path, monkeypatch):
    """A scratch project root with a real git repo (for gitguard/commit
    tests).  PROJECT_ROOT is monkeypatched to it via the edd.config module.
    """
    from edd import config as cfg_mod
    monkeypatch.setattr(cfg_mod, 'PROJECT_ROOT', tmp_path)
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    subprocess.run(['git', '-C', str(tmp_path), 'config', 'user.email',
                    't@t.t'], check=True)
    subprocess.run(['git', '-C', str(tmp_path), 'config', 'user.name',
                    'tester'], check=True)
    return tmp_path


@pytest.fixture
def todo_file(tmp_path):
    """A valid todo_v2.md with one open gap entry."""
    from edd import todo_v2
    entries = todo_v2.generate(
        {'gap_demo': {'configs': ['i8_gfortran'], 'fail_type': 'BUILD_FAIL',
                      'kind': 'e2e_single'}}, [], None)
    p = tmp_path / 'todo_v2.md'
    todo_v2.write(p, entries)
    return p


@pytest.fixture
def sample_bench_output():
    return """PASS: 131
        CRASHED(exit=-11)   D11-01-1A       0.5s
        FAIL        D11-01-1B       10 diffs
        TIMEOUT     T03-13-1A       10.0s
        SLOW        S01-01-1A       99.9s
        PASS: 128
    """
