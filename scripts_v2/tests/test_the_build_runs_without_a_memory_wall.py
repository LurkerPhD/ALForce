"""The build runs at full parallelism, under NO memory cgroup wall.

A cgroup ``MemoryMax`` wall once wrapped the WHOLE batch — one scope per
compiler config.  A single compile crossing it killed the entire scope
(ninja: ``build stopped: interrupted by user``), and every remaining target
then had to be rebuilt ALONE: measured on 016-json-fortran, the batch died at
step 512 of 4055 and ~1488 targets were recompiled one at a time, turning a
~5 minute cached regression into ~an hour.

That wall is gone.  The bound is parallelism (one worker per config, cores
split between them) plus each job's bounded SIZE; the kernel kills at most
ONE compiler, ``ninja -k 0`` carries on with the rest, and
``_build_with_victim_requeue`` re-runs that one alone to tell a pressure kill
from a real error.  This pins the absence of the wall.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import runner  # noqa: E402


class _FakePopen:
    """Stand-in for subprocess.Popen that records the argv and emits nothing."""

    def __init__(self, cmd, **kw):
        self.cmd = list(cmd)
        self.stdout = iter(())

    def wait(self):
        return 0


def test_cmake_spawns_the_command_directly(monkeypatch, tmp_path):
    """_cmake runs the command it is given — never a systemd-run wrapper."""
    seen = {}

    def fake_popen(cmd, **kw):
        p = _FakePopen(cmd)
        seen['cmd'] = p.cmd
        return p

    monkeypatch.setattr(runner.subprocess, 'Popen', fake_popen)
    cmd = ['ninja', '-k', '0', 'f2c_some_target_cpp']
    rc, _lines = runner._cmake(cmd, env={}, log_path=tmp_path / 'build.log')

    assert rc == 0
    assert seen['cmd'] == cmd
    assert 'systemd-run' not in seen['cmd']


def test_the_memory_wall_helpers_are_gone():
    """The wall and its helpers no longer exist on the module.

    A regression re-adding them would also re-add the whole-batch kill: the
    scope wraps every target, so one crossing ends the batch.  Fail loudly if
    they come back without this test being revisited.
    """
    for name in ('_mem_capped', '_mem_budget_bytes', '_cgroup_kill',
                 '_systemd_run_available', '_MEM_BUDGET'):
        assert not hasattr(runner, name), f"{name} is back — see this file's docstring"
