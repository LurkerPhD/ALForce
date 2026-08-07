"""CLI dispatch tests: bare ``test.py`` defaults to ``update``."""
import importlib.util
import sys
from pathlib import Path

import pytest

V2_TEST = Path(__file__).resolve().parents[1] / 'test.py'
sys.path.insert(0, str(V2_TEST.parent))

spec = importlib.util.spec_from_file_location('v2test_cli_dispatch', V2_TEST)
v2test = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v2test)

_UPDATE_DEFAULTS = dict(fc=None, i=None, jobs=16, mode='release',
                        verbose=False)


def _install_fakes(monkeypatch):
    """Replace the four cmd_* entry points with recorders."""
    called = {}
    for name in ('cmd_update', 'cmd_run', 'cmd_list', 'cmd_report'):
        cmd = name[4:]  # update / run / list / report

        def make(cmd=cmd):
            def fake(args):
                called[cmd] = args
                return 0
            return fake

        monkeypatch.setattr(v2test, name, make())
    return called


@pytest.mark.parametrize('argv,expected', [
    (['test.py'], 'update'),
    (['test.py', 'update'], 'update'),
    (['test.py', 'run'], 'run'),
    (['test.py', 'list'], 'list'),
    (['test.py', 'report'], 'report'),
])
def test_dispatch(monkeypatch, argv, expected):
    called = _install_fakes(monkeypatch)
    monkeypatch.setattr(sys, 'argv', argv)
    assert v2test.main() == 0
    assert set(called) == {expected}


def test_bare_defaults_to_update_with_update_defaults(monkeypatch):
    called = _install_fakes(monkeypatch)
    monkeypatch.setattr(sys, 'argv', ['test.py'])
    assert v2test.main() == 0
    args = called['update']
    assert {k: getattr(args, k) for k in _UPDATE_DEFAULTS} == _UPDATE_DEFAULTS


def test_update_flags_reach_cmd_update(monkeypatch):
    called = _install_fakes(monkeypatch)
    monkeypatch.setattr(sys, 'argv',
                        ['test.py', 'update', '--fc', 'gfortran', '-i', '8',
                         '-j', '4', '--mode', 'debug', '-v'])
    assert v2test.main() == 0
    args = called['update']
    assert (args.fc, args.i, args.jobs, args.mode, args.verbose) == \
        ('gfortran', 8, 4, 'debug', True)
