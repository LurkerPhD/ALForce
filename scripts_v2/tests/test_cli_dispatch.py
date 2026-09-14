"""CLI dispatch tests: bare ``test.py`` defaults to ``run`` (the former
``update`` behavior — every run syncs todo_v2.yml)."""
import importlib.util
import sys
from pathlib import Path

import pytest

V2_TEST = Path(__file__).resolve().parents[1] / 'test.py'
sys.path.insert(0, str(V2_TEST.parent))

spec = importlib.util.spec_from_file_location('v2test_cli_dispatch', V2_TEST)
v2test = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v2test)

# Parallelism is deliberately NOT a flag: the runner always uses every
# logical core, so there is no `jobs` attribute to assert on.
_RUN_DEFAULTS = dict(names=[], filter='', kind=None, fc=None, i=None,
                     mode='release', cc='g++', verbose=False,
                     purge=False)


def _install_fakes(monkeypatch):
    """Replace the three cmd_* entry points with recorders."""
    called = {}
    for name in ('cmd_run', 'cmd_list', 'cmd_report'):
        cmd = name[4:]  # run / list / report

        def make(cmd=cmd):
            def fake(args):
                called[cmd] = args
                return 0
            return fake

        monkeypatch.setattr(v2test, name, make())
    return called


@pytest.mark.parametrize('argv,expected', [
    (['test.py'], 'run'),
    (['test.py', 'run'], 'run'),
    (['test.py', 'list'], 'list'),
    (['test.py', 'report'], 'report'),
])
def test_dispatch(monkeypatch, argv, expected):
    called = _install_fakes(monkeypatch)
    monkeypatch.setattr(sys, 'argv', argv)
    assert v2test.main() == 0
    assert set(called) == {expected}


def test_bare_defaults_to_run_with_run_defaults(monkeypatch):
    called = _install_fakes(monkeypatch)
    monkeypatch.setattr(sys, 'argv', ['test.py'])
    assert v2test.main() == 0
    args = called['run']
    assert {k: getattr(args, k) for k in _RUN_DEFAULTS} == _RUN_DEFAULTS


def test_run_flags_reach_cmd_run(monkeypatch):
    called = _install_fakes(monkeypatch)
    monkeypatch.setattr(sys, 'argv',
                        ['test.py', 'run', '--fc', 'gfortran', '-i', '8',
                         '--mode', 'debug', '-v'])
    assert v2test.main() == 0
    args = called['run']
    assert (args.fc, args.i, args.mode, args.verbose) == \
        ('gfortran', 8, 'debug', True)
    assert not hasattr(args, 'jobs')
