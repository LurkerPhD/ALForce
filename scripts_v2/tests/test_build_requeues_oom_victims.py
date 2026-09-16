"""A build victim of memory pressure is re-queued, not reported as a failure.

A full run reported 712 CPP_BUILD_FAIL where the same suite, run warm or in
smaller batches, reports those stems PASS.  The kernel was killing compilers:

    Memory cgroup out of memory: Killed process 613828 (cc1plus)
      anon-rss:2117888kB
      oom_memcg=.../run-r361791dd95884a109b5115b457d9ff46.scope

A killed compile writes nothing.  The artifact check then reports
CPP_BUILD_FAIL, and that reads as a transpiler bug in a stem that did nothing
wrong -- 38 of them in one run, whose "failure" moved with scheduling.

WHY RE-RUNNING IS THE RIGHT ANSWER, and needs no OOM detection.  Every attempt
to identify an OOM from the outside has failed here: systemd reported
`Result=success` for a scope in which a process was OOM-killed; `memory.events`
is unreadable once the scope's cgroup is reclaimed (and with oom.group set, the
reader is killed with the group); a bare rc 137 is any SIGKILL at all.

The retry does not need to detect anything, because the OUTCOME decides:

    killed by pressure  -> nothing was written -> the work is still pending
                           -> re-running it alone completes it
    genuine error       -> the compiler wrote `error:` -> re-running it alone
                           fails the same way

So the victim is re-queued once, ALONE (which is the user's own terminal
condition: only a task that fails when nothing else is running is a real
failure), and the retry's result IS the verdict.  No inference, no heuristics.

This also spends no throughput: the batch runs at full parallelism and only the
victims are re-run, so a healthy build pays nothing.  The failed-target list is
already captured live (`FAILED:` lines) — this is what that list is for.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import runner  # noqa: E402


@pytest.fixture
def recording(monkeypatch, tmp_path):
    """Replace _cmake with a scripted runner that writes REAL artifacts.

    ``rcs_for`` maps a target to the return codes it produces in order, so a
    test says "this one dies first, then succeeds".  A success CREATES the
    artifact the caller's check looks for and a failure leaves it absent — the
    test therefore exercises the real success criterion (`_artifact_present`),
    not a stand-in for it.
    """
    build_dir = tmp_path
    calls = []

    def install(rcs_for):
        def fake(cmd, env, log_path, cwd=None, on_line=None, append=False):
            rest = cmd[cmd.index('0') + 1:]
            jobs = 1
            if rest[:1] == ['-j']:
                jobs = int(rest[1])
                rest = rest[2:]
            tgts = list(rest)
            # `-k 0`: every target is attempted, so SEVERAL can fail in one
            # invocation.  Each target's script decides independently; the
            # survivors get their artifacts, exactly as a real run leaves them.
            dead, rc = [], 0
            for t in tgts:
                seq = rcs_for.get(t)
                if seq:
                    r = seq.pop(0) if len(seq) > 1 else seq[0]
                    if r:
                        dead.append(t)
                        rc = r
                        continue
                art = (build_dir / 'gen'
                       / t.removeprefix('f2c_').removesuffix('_cpp'))
                art.mkdir(parents=True, exist_ok=True)
                (art / t).write_text('artifact')
            calls.append({'jobs': jobs, 'targets': tgts, 'rc': rc})
            if on_line:
                for t in dead:
                    on_line(f'FAILED: gen/{t}/CMakeFiles/{t}.dir/x.cpp.o')
            return rc, []
        monkeypatch.setattr(runner, '_cmake', fake)
        return calls

    return build_dir, install


def _cmd_for(n_jobs, targets):
    cmd = ['ninja', '-k', '0']
    if n_jobs > 1:
        cmd += ['-j', str(n_jobs)]
    return cmd + list(targets)


BATCH = ['f2c_a_cpp', 'f2c_b_cpp', 'f2c_c_cpp']


def _requeue(install, build_dir, rcs_for, jobs=6):
    install(rcs_for)
    return runner._build_with_victim_requeue(
        _cmd_for, {}, build_dir / 'build.log', build_dir, jobs, list(BATCH))


def test_a_victim_that_passes_alone_is_not_a_failure(recording):
    """The whole point: pressure-killed, then fine when it runs alone."""
    build_dir, install = recording
    failed = _requeue(install, build_dir, {'f2c_b_cpp': [137, 0]})
    assert failed == set(), (
        'a target that dies under pressure and then completes alone must be '
        're-queued, not reported as a failure')


def test_a_real_error_is_still_reported(recording):
    """A genuine compile error survives isolation — that is the verdict."""
    build_dir, install = recording
    failed = _requeue(install, build_dir, {'f2c_b_cpp': [1]})
    assert failed == {'f2c_b_cpp'}, (
        'a target that fails again when it is the only thing running is a real '
        'failure and must be reported')


def test_only_the_victims_are_re_run(recording):
    """A healthy build pays nothing; a hurt one re-runs only what died."""
    build_dir, install = recording
    calls = install({'f2c_b_cpp': [137, 0]})
    runner._build_with_victim_requeue(
        _cmd_for, {}, build_dir / 'build.log', build_dir, 6, list(BATCH))

    assert calls[0]['targets'] == BATCH, 'the batch must go out whole'
    requeues = calls[1:]
    assert requeues, 'the victim was never re-run'
    for c in requeues:
        assert c['targets'] == ['f2c_b_cpp'], (
            f'only the failed target should be re-run, got {c["targets"]}')
        assert c['jobs'] == 1, (
            'the re-run must be ALONE — one job is the user terminal '
            'condition: failing with nothing else running is a real failure')


def test_several_victims_are_each_re_run_alone(recording):
    """Each victim gets its own isolated re-run, never re-batched together.

    Batching them would re-create the very contention that killed them.
    """
    build_dir, install = recording
    calls = install({'f2c_a_cpp': [137, 0], 'f2c_c_cpp': [137, 0]})
    failed = runner._build_with_victim_requeue(
        _cmd_for, {}, build_dir / 'build.log', build_dir, 6, list(BATCH))

    assert failed == set()
    requeues = calls[1:]
    assert sorted(c['targets'][0] for c in requeues) == \
        ['f2c_a_cpp', 'f2c_c_cpp'], 'each victim must be re-run exactly once'
    for c in requeues:
        assert len(c['targets']) == 1, (
            'victims must be isolated one at a time, not re-batched')
        assert c['jobs'] == 1


def test_a_healthy_build_is_one_call(recording):
    build_dir, install = recording
    calls = install({})
    failed = runner._build_with_victim_requeue(
        _cmd_for, {}, build_dir / 'build.log', build_dir, 6, list(BATCH))
    assert failed == set()
    assert len(calls) == 1, 'a clean batch must not pay a second pass'
