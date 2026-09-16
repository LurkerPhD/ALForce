"""A build the memory wall killed must back off, not fail the stem.

Parallelism is chosen from the core count (``jobs_per = n_cores //
len(configs)``) while the memory each build gets is a separate number
(``_mem_budget_bytes``).  Nothing reconciles them, and no constant can: how
much memory a compile needs depends on what is being built — the generated
``fmtmatrix`` turns 20120 cases into 34 huge SUBROUTINEs, and cc1plus peaks at
2.1 GB on one of them (measured 2026-09-16: ``Killed process 613828 (cc1plus)
anon-rss:2117888kB``).

The consequence was not a slow build.  The killed compile leaves no artifact,
the artifact-existence check then reports CPP_BUILD_FAIL, and that reads as a
transpiler bug in a stem that had done nothing wrong — 38 of them, whose
"failure" moved with scheduling and vanished when the same tests ran alone.

So the build must MEASURE what fits the wall instead of predicting it: run at
the chosen parallelism, and if the wall kills it, run with fewer at once.
Ninja is incremental, so a retry resumes rather than restarts.  The loop
terminates at ``-j 1``, where the wall remains the backstop for the single
translation unit too heavy to fit at any parallelism — which is what a wall is
for, and is not the same thing as blaming the test.

These tests drive the real function with a fake runner, so they pin the
behaviour (does it back off, does it resume, does it stop) without compiling
anything.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import runner  # noqa: E402


@pytest.fixture
def recorded(monkeypatch):
    """Replace _cmake with a scripted runner; record (jobs, append) per call.

    The wall's own preconditions are installed too, so the retry loop is
    exercised through the real :func:`runner._cgroup_kill` rather than around
    it — a 137 only means "the wall did it" when a budget was applied and
    systemd honoured it, and these tests must run under that conjunction for
    their result to mean anything.
    """
    monkeypatch.setattr(runner, '_MEM_BUDGET', 8 << 30, raising=False)
    monkeypatch.setattr(runner, '_systemd_run_available', lambda: True)
    calls = []

    def install(rcs):
        def fake(cmd, env, log_path, cwd=None, on_line=None, append=False):
            # The argv carries `-j N`; parse it back so the test asserts on
            # the parallelism actually requested, not on an internal variable.
            jobs = 1
            if '-j' in cmd:
                jobs = int(cmd[cmd.index('-j') + 1])
            calls.append({'jobs': jobs, 'append': append})
            return rcs[min(len(calls) - 1, len(rcs) - 1)], []
        monkeypatch.setattr(runner, '_cmake', fake)
        return calls

    return install


def _cmd_for_jobs(n):
    cmd = ['ninja', '-k', '0']
    if n > 1:
        cmd += ['-j', str(n)]
    return cmd + ['target']


def _run(jobs):
    return runner._build_with_backoff(
        _cmd_for_jobs, {}, Path('/dev/null'), Path('/tmp'), jobs)


def test_a_killed_build_backs_off_and_resumes(recorded):
    """rc 137 halves the parallelism and retries, appending the log."""
    calls = recorded([137, 0])
    rc, used = _run(6)

    assert [c['jobs'] for c in calls] == [6, 3], (
        'the killed attempt was not retried at half the parallelism')
    assert calls[0]['append'] is False and calls[1]['append'] is True, (
        'the retry truncated the log, throwing away the evidence of the kill')
    assert rc == 0 and used == 3


def test_it_keeps_halving_until_it_fits(recorded):
    """Several kills each halve again — the machine's size is not assumed."""
    calls = recorded([137, 137, 137, 0])
    rc, used = _run(16)
    assert [c['jobs'] for c in calls] == [16, 8, 4, 2]
    assert rc == 0 and used == 2


def test_a_build_that_fits_is_untouched(recorded):
    """The common case pays nothing: one call, the parallelism asked for."""
    calls = recorded([0])
    rc, used = _run(6)
    assert len(calls) == 1 and calls[0]['jobs'] == 6
    assert rc == 0 and used == 6


def test_the_backoff_stops_at_one_job(recorded):
    """-j 1 is the floor: the wall stays the backstop for a single TU."""
    calls = recorded([137])
    rc, used = _run(2)
    assert [c['jobs'] for c in calls] == [2, 1], (
        'it must reach -j 1 and stop there, never loop or go to zero')
    assert rc == 137 and used == 1


def test_a_real_compile_error_is_not_retried(recorded):
    """Only a cgroup kill backs off — a genuine build failure must surface.

    Retrying a compiler error would hide it behind a slower build and a
    different message, which is the opposite of what the caller needs.
    """
    calls = recorded([1])
    rc, used = _run(6)
    assert len(calls) == 1, 'a non-kill failure was retried'
    assert rc == 1


def test_the_kill_predicate_needs_the_wall_to_have_been_applied(monkeypatch):
    """137 alone is not proof — any SIGKILL looks the same.

    The wall is ours only when a budget was set AND systemd honoured it.
    Without that conjunction a 137 is some other process's kill and retrying
    would be superstition.
    """
    monkeypatch.setattr(runner, '_MEM_BUDGET', 8 << 30, raising=False)
    monkeypatch.setattr(runner, '_systemd_run_available', lambda: True)
    assert runner._cgroup_kill(137) is True
    assert runner._cgroup_kill(1) is False, 'a normal failure is not a kill'

    monkeypatch.setattr(runner, '_MEM_BUDGET', None, raising=False)
    assert runner._cgroup_kill(137) is False, (
        'with no budget applied there is no wall to blame')
