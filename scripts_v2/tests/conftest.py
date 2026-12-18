"""Shared pytest fixtures for scripts_v2 tests.

Fixture data that must not be committed lives under fixtures/ (gitignored);
most tests build their data in tmp_path instead and only borrow small
static samples from fixtures/.
"""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FIXTURES = Path(__file__).resolve().parent / 'fixtures'
_LIVE_REPO_ROOT = Path(__file__).resolve().parents[2]
_LIVE_DB = (_LIVE_REPO_ROOT / '.alforce' / 'state.db').resolve()
_LIVE_RESULTS_YAML = (_LIVE_REPO_ROOT / 'tests' / 'cache' / '0_fingerprints.yaml').resolve()


@pytest.fixture(autouse=True)
def _forbid_live_repo_state_writes(monkeypatch):
    """Fail immediately if a test writes to the live repo state DB or cache."""
    from edd import runner as runner_mod
    from edd import store as store_mod

    orig_init = store_mod.Store.__init__
    orig_save = runner_mod.save_results

    def guarded_init(self, db_path=None):
        target = (Path(db_path).expanduser().resolve()
                  if db_path is not None else store_mod.default_db_path())
        if target == _LIVE_DB:
            raise AssertionError(
                f'Test attempted to open live repo state DB {target}; '
                'isolate via tmp_path / todo_path / ALFORCE_DB_PATH'
            )
        return orig_init(self, db_path)

    def guarded_save(results, results_dir=None):
        if Path(runner_mod.RESULTS_YAML).resolve() == _LIVE_RESULTS_YAML:
            raise AssertionError(
                f'Test attempted to write live {runner_mod.RESULTS_YAML}; '
                'monkeypatch runner.RESULTS_YAML or save_results'
            )
        return orig_save(results, results_dir)

    monkeypatch.setattr(store_mod.Store, '__init__', guarded_init)
    monkeypatch.setattr(runner_mod, 'save_results', guarded_save)


@pytest.fixture
def fake_args():
    """Minimal argparse-style args object for flow modules."""
    class Args:
        agent = None
        max_iterations = 100
        jobs = 4
        strategy = 'overwrite'
        keep_going = False
        fix = False
        advance = None
        mode = 'debug'
        resume = False
        retry = False
        reset = False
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
    """A valid .alforce/state.db with one open gap entry."""
    from edd import todo_v2
    entries = todo_v2.generate(
        {'gap_demo': {'configs': ['i8_gfortran'], 'fail_type': 'BUILD_FAIL',
                      'kind': 'e2e_single'}}, [], None)
    p = tmp_path / '.alforce/state.db'
    todo_v2.write(p, entries)
    return p
