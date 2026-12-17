"""Flow-level tests for the TDD flow (edd/modules/tdd_mods.py), with the
agent and verify gates mocked — the flow machinery, contract validation,
git guard and todo_v2 bookkeeping are exercised for real.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import agent as agent_mod  # noqa: E402
from edd import lock as lock_mod  # noqa: E402
from edd import report as report_mod  # noqa: E402
from edd import todo_v2  # noqa: E402
from edd import verify  # noqa: E402
from edd.mod import ABORT, AGENT_FAILED, EXIT, NEXT, FlowCtx, run_flow  # noqa: E402
from edd.modules import tdd_mods  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_build_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(lock_mod, '_lock_path', lambda: tmp_path / '.test_build.lock')


@pytest.fixture
def flow_env(tmp_project, fake_args, monkeypatch):
    """A scratch git repo with one committed file, an open todo entry,
    and all heavy gates mocked.  The full-regression gate runs the REAL
    run_full_regression (side effects: save + todo_v2 sync) with run_all
    stubbed to report the entry PASSing on all 4 configs — so the sync
    moves it to done and the loop exits, exactly like production."""
    monkeypatch.setattr(agent_mod, 'run', lambda *a, **k: 0)
    monkeypatch.setattr(verify, 'verify_regression', lambda *a, **k: True)
    monkeypatch.setattr(verify, 'verify_unit_test_passes', lambda *a, **k: True)

    from edd import runner as runner_mod
    monkeypatch.setattr(runner_mod, 'run_all', lambda *a, **k: [
        runner_mod.RunResult('gap_demo', fc, i8, runner_mod.PASS)
        for fc, i8 in (('gfortran', False), ('gfortran', True),
                       ('ifort', False), ('ifort', True))])
    monkeypatch.setattr(runner_mod, 'save_results', lambda *a, **k: None)
    # The mocked suite must agree with the mocked run_all results: the
    # entry selector checks discover_tests() and skips entries whose test
    # does not exist (stale entries can never be fixed by src/).  run_all
    # reporting gap_demo results implies gap_demo IS a discovered test.
    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: ['gap_demo'])
    monkeypatch.setattr(runner_mod, 'load_blacklist', lambda: {})
    monkeypatch.setattr(verify, 'PROJECT_ROOT', tmp_project)

    (tmp_project / 'src').mkdir()
    f = tmp_project / 'src' / 'passes' / 'a.py'
    f.parent.mkdir(parents=True)
    f.write_text('original')
    # minimal user-owned prompt template (real flow reads config.json)
    (tmp_project / 'config.json').write_text(json.dumps(
        {'prompt': {'tdd': ['处理问题: {first_todo}，流程为（严格按照该顺序执行）：',
                            '1. 只允许修改 src/']}}))
    # the repair-test-case skill the need_help path dispatches
    skill = tmp_project / '.github' / 'skills' / 'repair-test-case' \
        / 'SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.write_text(
        '# repair-test-case\n\nRepair ONLY the test infra (e.g. '
        'CMakeLists.txt wiring). Never weaken the test, never touch '
        'src/. Verify the test still FAILs for the intended reason.')
    subprocess.run(['git', '-C', str(tmp_project), 'add', '-A'], check=True)
    subprocess.run(['git', '-C', str(tmp_project), 'commit', '-qm', 'base'],
                   check=True)

    entries = todo_v2.generate(
        {'gap_demo': {'configs': ['i8_gfortran'], 'fail_type': 'BUILD_FAIL',
                      'kind': 'e2e_single'}}, [], None)
    todo_path = tmp_project / '.alforce/state.db'
    todo_v2.write(todo_path, entries)

    ctx = FlowCtx(args=fake_args, root=tmp_project, todo_path=todo_path)
    return ctx, tmp_project


def _write_report(root, entry_id, conclusion='fixed', files=None):
    p = report_mod.report_path(root, entry_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({
        'schema_version': 1, 'id': entry_id, 'conclusion': conclusion,
        'root_cause': 'root', 'files_changed': files
        or ['src/passes/a.py'],
        'verification': [{'command': 'pytest x', 'result': 'pass'}]}))


def _agent_report_sequence(root, entry_id, steps):
    """Stateful agent mock driven by an explicit step list.  Each step is:

    - ``1``                 → agent run fails (rc=1)
    - ``None``              → agent returns 0 but writes NO report
    - ``(conclusion, files)`` → agent writes a report and returns 0

    The sequence is consumed once per agent call; the last step repeats if
    the flow retries past the end.  Lets a test exercise the unbounded
    retry path (git guard, contract, scope checks) to a successful end
    without looping forever.
    """
    calls = {'n': 0}

    def fake(*a, **k):
        calls['n'] += 1
        step = steps[min(calls['n'] - 1, len(steps) - 1)]
        if step == 1:
            return 1
        if step is None:
            return 0
        conclusion, files = step
        _write_report(root, entry_id, conclusion=conclusion, files=files)
        return 0
    return fake


def test_blacklisted_entry_not_dispatched(flow_env, monkeypatch):
    """A blacklisted test's configs are unconditionally SKIPped by the
    runner, so verify_regression (all PASS) can never pass and dispatching
    it would retry the agent forever (the sizeRev incident: 2 SKIP + 2
    PASS → "still failing" on every loop).  The dispatch selector must
    treat blacklisted entries like FORTRAN_BUILD_FAIL — unreachable by
    any src/ change — and never hand them to the agent."""
    from edd import runner as runner_mod
    # gap_demo is blacklisted in the gfortran group (entry is open in
    # .alforce/state.db from the flow_env fixture)
    monkeypatch.setattr(runner_mod, 'load_blacklist',
                        lambda: {'gfortran': {'gap_demo'}})
    entries = todo_v2.parse(flow_env[1] / '.alforce/state.db')
    assert tdd_mods._dispatchable_open(entries) is None


def test_focus_entry_not_found(flow_env):
    ctx, _ = flow_env
    ctx.args.entry = 'no_such'
    sig = run_flow(ctx, ['todo_parse', 'todo_focus_entry'])
    assert sig == ABORT


def test_focus_entry_done_skips(flow_env):
    ctx, root = flow_env
    todo_v2.mark_done(root / '.alforce/state.db', 'gap_demo')
    ctx.args.entry = 'gap_demo'
    sig = run_flow(ctx, ['todo_parse', 'todo_focus_entry'])
    assert sig == EXIT


def test_full_success_path_commits_and_marks_done(flow_env):
    ctx, root = flow_env
    _write_report(root, 'gap_demo')
    # the "fix": modify the tracked src file
    f = root / 'src' / 'passes' / 'a.py'
    f.write_text('fixed')
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig != ABORT
    entries = todo_v2.parse(root / '.alforce/state.db')
    assert entries[0].status == 'done'
    # committed by the flow; only src/ must be clean (tdd_log/ and
    # .alforce/state.db are expected flow artifacts, untracked by design)
    out = subprocess.run(['git', '-C', str(root), 'log', '--oneline'],
                         capture_output=True, text=True).stdout
    assert 'fix: gap_demo' in out
    status = subprocess.run(['git', '-C', str(root), 'status', '--porcelain'],
                            capture_output=True, text=True).stdout
    assert not any(line.strip().startswith('src/') for line in status.splitlines())


def test_missing_report_retries_until_success(flow_env, monkeypatch):
    ctx, root = flow_env
    # single run: agent writes the report once; contract check passes;
    # full-regression sync moves the entry to done (no retry needed)
    monkeypatch.setattr(agent_mod, 'run', _agent_report_sequence(
        root, 'gap_demo', [('fixed', None)]))
    f = root / 'src' / 'passes' / 'a.py'
    f.write_text('fixed')
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig != ABORT
    entries = todo_v2.parse(root / '.alforce/state.db')
    # verified in one run — sync marks done
    assert entries[0].status == 'done'


def test_agent_failure_stops_without_redispatch_and_preserves_work(flow_env, monkeypatch):
    ctx, root = flow_env
    calls = []
    candidate = root / 'src' / 'passes' / 'a.py'

    def fail(*a, **k):
        calls.append(1)
        candidate.write_text('unfinished fix')
        todo_v2.mark_done(ctx.todo_path, 'gap_demo')
        return 1

    monkeypatch.setattr(agent_mod, 'run', fail)
    assert run_flow(ctx, tdd_mods.tdd_flow(ctx.args)) == AGENT_FAILED
    assert calls == [1]
    assert todo_v2.parse(ctx.todo_path)[0].status == 'open'
    assert candidate.read_text() == 'unfinished fix'
    assert 'fix: gap_demo' not in subprocess.run(
        ['git', '-C', str(root), 'log', '--oneline'], check=True,
        capture_output=True, text=True).stdout


def test_bad_report_conclusion_retries_until_fixed(flow_env, monkeypatch):
    ctx, root = flow_env
    # first report is not_fixed (contract RETRY → loop retries), second
    # is fixed → done.  The loop's only end condition is todo_v2.
    monkeypatch.setattr(agent_mod, 'run', _agent_report_sequence(
        root, 'gap_demo', [('not_fixed', None), ('fixed', None)]))
    f = root / 'src' / 'passes' / 'a.py'
    f.write_text('fixed')
    run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    entries = todo_v2.parse(root / '.alforce/state.db')
    assert entries[0].status == 'done'
    assert 'fix: gap_demo' in subprocess.run(
        ['git', '-C', str(root), 'log', '--oneline'],
        capture_output=True, text=True).stdout


def test_need_help_dispatches_repair_and_loops(flow_env, monkeypatch):
    """need_help means the committed test case itself is broken (build
    config / infra) — outside the reach of a src/ fix.  The flow must
    NEVER add a skip (user rule) and must NOT stop for a human: it
    automatically dispatches the repair-test-case skill (a second agent
    run).  The repair agent COMMITS the repaired test infra; RETRY then
    restarts the loop body so the entry is re-picked and the real src/
    fix runs with the repaired test."""
    ctx, root = flow_env
    calls = []

    def fake(prompt, label, root_, agent=None, continue_session=False,
             log_path=None):
        calls.append(label)
        if label.startswith('tdd fix') and 'repair' not in label:
            if any('repair' in c for c in calls):
                # second dispatch (after repair): real src/ fix succeeds
                (root / 'src' / 'passes' / 'a.py').write_text(
                    'real fix')
                _write_report(root, 'gap_demo')   # fixed
            else:
                _write_report(root, 'gap_demo', conclusion='need_help')
        elif label.startswith('repair test case'):
            # repair agent: fix the test infra and COMMIT it
            cmk = root / 'tests' / 'e2e_multi' / 'gap_demo' / 'CMakeLists.txt'
            cmk.parent.mkdir(parents=True, exist_ok=True)
            cmk.write_text('repaired wiring')
            subprocess.run(['git', '-C', str(root), 'add', '--',
                            str(cmk)], check=True)
            subprocess.run(['git', '-C', str(root), 'commit', '-qm',
                            'test: gap_demo — test-infra fix'], check=True)
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig != ABORT
    # tdd fix (need_help) → repair → tdd fix again (real fix, after RETRY)
    assert calls[0].startswith('tdd fix')
    assert calls[1].startswith('repair test case')
    assert calls[2].startswith('tdd fix')
    # the repair commit exists; the second dispatch's src/ fix is committed
    log = subprocess.run(['git', '-C', str(root), 'log', '--oneline'],
                         capture_output=True, text=True).stdout
    assert 'test-infra fix' in log
    assert 'fix: gap_demo' in log
    # entry went through repair and reached done — never skipped
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'done'


def test_need_help_repair_agent_failure_stops(flow_env, monkeypatch):
    """If the repair agent fails, the loop stops with the entry OPEN (no
    skip) — a future invocation retries."""
    ctx, root = flow_env
    calls = {'n': 0}

    def fake(prompt, label, root_, agent=None, continue_session=False,
             log_path=None):
        calls['n'] += 1
        if label.startswith('tdd fix'):
            _write_report(root, 'gap_demo', conclusion='need_help')
            return 0
        return 1   # repair agent fails

    monkeypatch.setattr(agent_mod, 'run', fake)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig == AGENT_FAILED
    assert calls['n'] == 2
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'open'
    assert 'fix: gap_demo' not in subprocess.run(
        ['git', '-C', str(root), 'log', '--oneline'],
        capture_output=True, text=True).stdout  # nothing committed


def test_need_help_preserves_verified_src_fix_same_round(flow_env,
                                                         monkeypatch):
    """A need_help report where the fixer BOTH fixed src/ (real edits) AND
    found a test-infra defect must NOT roll back the src/ fix and must NOT
    RETRY a whole new round.  Instead: src/ is committed to preserve it,
    the repair agent fixes the infra, and the entry completes in THIS
    round (no second tdd-fix dispatch) — a clean workspace at the end.

    Regression: previously src/ was always rolled back, so a correct fix
    was lost every round and the entry looped forever (observed
    2026-08-29: gap_preproc_include_buildtime_inc, 3+ cycles)."""
    ctx, root = flow_env
    calls = []

    def fake(prompt, label, root_, agent=None, continue_session=False,
             log_path=None):
        calls.append(label)
        if label.startswith('tdd fix'):
            # fixer fixes src/ AND finds an infra defect → need_help
            (root / 'src' / 'passes' / 'a.py').write_text('real src fix')
            _write_report(root, 'gap_demo', conclusion='need_help')
        elif label.startswith('repair test case'):
            # repair agent fixes infra and commits it
            cmk = root / 'tests' / 'e2e_multi' / 'gap_demo' / 'CMakeLists.txt'
            cmk.parent.mkdir(parents=True, exist_ok=True)
            cmk.write_text('repaired wiring')
            subprocess.run(['git', '-C', str(root), 'add', '--', str(cmk)],
                           check=True)
            subprocess.run(['git', '-C', str(root), 'commit', '-qm',
                            'test: gap_demo — test-infra fix'], check=True)
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    # fake the regression verify to pass: the module verify_regression calls
    # verify.verify_regression(entry, ...), and run_full_regression syncs
    # .alforce/state.db (the entry's status authority).
    monkeypatch.setattr(verify, 'verify_regression',
                        lambda entry, **kw: True)
    monkeypatch.setattr(verify, 'run_full_regression',
                        lambda **kw: todo_v2.mark_done(
                            root / '.alforce/state.db', 'gap_demo'))
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig != ABORT
    # ONE tdd fix, ONE repair — NO second tdd fix (no RETRY round)
    assert [c for c in calls if c.startswith('tdd fix')] == ['tdd fix gap_demo']
    assert 'repair test case gap_demo' in calls
    # both src fix and test-infra fix are committed; workspace clean
    log = subprocess.run(['git', '-C', str(root), 'log', '--oneline'],
                         capture_output=True, text=True).stdout
    assert 'fix: gap_demo' in log        # src fix preserved
    assert 'test-infra fix' in log       # infra repaired
    status = subprocess.run(['git', '-C', str(root), 'status', '--porcelain'],
                            capture_output=True, text=True).stdout
    # workspace clean for src/ and tests/ (.alforce/state.db is untracked in the
    # fixture tree and unrelated)
    assert not any(line.strip().startswith(('src/', 'tests/'))
                   for line in status.splitlines())
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'done'


def test_need_help_does_not_smuggle_edits(flow_env, monkeypatch):
    """need_help rolls back the fixer's uncommitted edits BEFORE the
    repair agent runs — a need_help report must not smuggle test/src
    edits past check_git_guard (which never runs on this path).  The
    repair starts from a clean transaction, and no skip is added (user
    rule)."""
    ctx, root = flow_env
    # a tracked test file in the base tree
    cmk = root / 'tests' / 'e2e_multi' / 'gap_demo' / 'CMakeLists.txt'
    cmk.parent.mkdir(parents=True, exist_ok=True)
    cmk.write_text('original wiring')
    subprocess.run(['git', '-C', str(root), 'add', '-A'], check=True)
    subprocess.run(['git', '-C', str(root), 'commit', '-qm', 'add test'],
                   check=True)

    def fake(prompt, label, root_, agent=None, continue_session=False,
             log_path=None):
        if label.startswith('tdd fix'):
            _write_report(root, 'gap_demo', conclusion='need_help')
            cmk.write_text('weakened wiring')      # smuggled test edit
            (root / 'src' / 'passes' / 'a.py').write_text('half fix')  # src edit
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert cmk.read_text() == 'original wiring'          # test edit rolled back
    status = subprocess.run(['git', '-C', str(root), 'status', '--porcelain'],
                            capture_output=True, text=True).stdout
    assert not any(line.strip().startswith(('src/', 'tests/'))
                   for line in status.splitlines())


def test_out_of_scope_files_retries_until_valid(flow_env, monkeypatch):
    ctx, root = flow_env
    # first report declares a tests/ file (contract RETRY → loop retries),
    # second is valid → done
    monkeypatch.setattr(agent_mod, 'run', _agent_report_sequence(
        root, 'gap_demo', [('fixed', ['tests/evil.f']),
                           ('fixed', None)]))
    f = root / 'src' / 'passes' / 'a.py'
    f.write_text('fixed')
    run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    entries = todo_v2.parse(root / '.alforce/state.db')
    assert entries[0].status == 'done'


def test_no_src_changes_done_entry_finishes(flow_env, monkeypatch):
    """Hard guard failure ('no src/ changes found') when the fixer's own
    test.py run already moved the entry to done via incremental sync must
    FINISH, not reopen — reopening re-dispatches a fixed stem that has
    nothing left to change and loops forever (observed: a committed fix
    was reopened and every retry failed with 'no src/ changes found')."""
    ctx, root = flow_env
    calls = {'n': 0}

    def fake(*a, **k):
        calls['n'] += 1
        todo_v2.mark_done(root / '.alforce/state.db', 'gap_demo')
        _write_report(root, 'gap_demo')   # fixed, but no src/ change
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig != ABORT
    assert calls['n'] == 1          # never blind-retried
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'done'


def test_no_src_changes_open_entry_stops_loop_stays_open(flow_env, monkeypatch):
    """Hard guard failure with the entry still open means the fixer left
    no src/ change and retrying cannot self-heal.  The flow must stop this
    run without blind-retrying forever AND without adding a skip (user
    rule): the entry stays open for a future invocation to retry."""
    ctx, root = flow_env
    calls = {'n': 0}

    def fake(*a, **k):
        calls['n'] += 1
        _write_report(root, 'gap_demo')   # claims fixed, but no src/ change
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig == EXIT
    assert calls['n'] == 1
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'open'
    # nothing committed for an abandoned attempt
    assert 'fix: gap_demo' not in subprocess.run(
        ['git', '-C', str(root), 'log', '--oneline'],
        capture_output=True, text=True).stdout


def test_unfixed_reports_hit_max_iterations(flow_env, monkeypatch):
    ctx, root = flow_env
    # Successful calls keep reporting not_fixed — the loop's dead-loop fuse
    # stops it (the entry stays open for a future run, never skipped)
    ctx.args.max_iterations = 3
    calls = []

    def not_fixed(*a, **k):
        calls.append(1)
        _write_report(root, 'gap_demo', conclusion='not_fixed')
        return 0

    monkeypatch.setattr(agent_mod, 'run', not_fixed)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig == NEXT
    assert len(calls) == 3
    entries = todo_v2.parse(root / '.alforce/state.db')
    assert entries[0].status == 'open'   # never skipped, still open


def test_commit_failure_keeps_done(flow_env, monkeypatch):
    ctx, root = flow_env
    _write_report(root, 'gap_demo')
    f = root / 'src' / 'passes' / 'a.py'
    f.write_text('fixed')
    # break the underlying git commit helper: commit fails but the entry
    # must stay done (mark_done already ran before commit_src)
    from edd import tdd as tdd_mod
    monkeypatch.setattr(tdd_mod, 'git_commit',
                        lambda *a, **k: (1, 'boom'))
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig != ABORT
    entries = todo_v2.parse(root / '.alforce/state.db')
    assert entries[0].status == 'done'


def test_a_refused_commit_reports_the_whole_reason(flow_env, monkeypatch,
                                                   capsys):
    """A rejected commit must name its cause, or nobody can fix it.

    The commit is a real ``git commit``, so it runs the repo's pre-commit
    gate — and the agent that wrote the src/ never saw that gate (its task
    book does not mention it).  Measured on 016-json-fortran (2026-10-08):
    the reason was truncated to the last 200 characters and printed at
    COMMIT level, so gate rejections read as ordinary noise, three verified
    fixes sat uncommitted for hours, and one had to be redone from scratch
    after a later rollback destroyed it.

    The gate's output is long, and the actionable part is EARLY — the
    offending rule and its location — followed by a metrics dump and the
    boilerplate override hint.  ``out[-200:]`` therefore keeps only the
    generic "FAILED" tail and drops the file:line that says what to fix.
    """
    ctx, root = flow_env
    _write_report(root, 'gap_demo')
    (root / 'src' / 'passes' / 'a.py').write_text('fixed')

    detail = 'src/parser/parser.py:1781: B105 hardcoded_password_string'
    reason = '\n'.join(
        ['[pre-commit] ruff: ok', '[pre-commit] vulture: ok',
         detail, '[pre-commit] FAILED: security lint.']
        + ['[bandit] scanned 51787 lines of code'] * 12
        + ['[bandit] Total issues (by severity): Low: 1',
           '[pre-commit] (override with: git commit --no-verify)'])

    from edd import tdd as tdd_mod
    monkeypatch.setattr(tdd_mod, 'git_commit',
                        lambda *a, **k: (1, reason))
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig != ABORT                      # contract: still non-fatal
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'done'
    out = capsys.readouterr().out
    assert detail in out, out                # what to fix, not just "FAILED"
    assert 'UNCOMMITTED' in out, out


def _git_log_names(root) -> str:
    return subprocess.run(['git', '-C', str(root), 'log', '--name-only'],
                          capture_output=True, text=True).stdout


def _git_status(root) -> str:
    return subprocess.run(['git', '-C', str(root), 'status', '--porcelain',
                           '--untracked-files=all'],
                          capture_output=True, text=True).stdout


def _write_report_raw(root, payload):
    p = report_mod.report_path(root, payload['id'])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload))


def test_new_test_file_undeclared_stops_round(flow_env, monkeypatch):
    """A normal fixer leaves a NEW test file it did not declare (and the
    report contract no longer accepts test paths).  The round must STOP
    before any verify/commit branch: the new file is preserved (never
    deleted), nothing is committed, and the entry stays open."""
    ctx, root = flow_env
    new = root / 'tests' / 'e2e_single' / 'gap_generated.f90'

    def fake(prompt, label, root_, agent=None, continue_session=False,
             log_path=None):
        (root / 'src' / 'passes' / 'a.py').write_text('fixed')
        new.parent.mkdir(parents=True, exist_ok=True)
        new.write_text('program p\nend program\n')
        _write_report(root, 'gap_demo')      # declares only src/
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))

    assert sig == EXIT
    assert new.exists(), 'new test file must be preserved, not deleted'
    assert new.read_text() == 'program p\nend program\n'
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'open'
    log = _git_log_names(root)
    assert 'fix: gap_demo' not in log
    assert 'discriminating variant' not in log
    status = _git_status(root)
    assert 'gap_generated.f90' in status           # still untracked
    assert 'src/passes/a.py' in status             # src fix left uncommitted


def test_staged_new_test_stops_round(flow_env, monkeypatch):
    """The same violation when the agent ``git add``s the new test: a
    staged-add is still this attempt's new test file and must stop the
    round with no commit."""
    ctx, root = flow_env
    new = root / 'tests' / 'e2e_single' / 'gap_generated.f90'

    def fake(prompt, label, root_, agent=None, continue_session=False,
             log_path=None):
        (root / 'src' / 'passes' / 'a.py').write_text('fixed')
        new.parent.mkdir(parents=True, exist_ok=True)
        new.write_text('program p\nend program\n')
        subprocess.run(['git', '-C', str(root), 'add', '--', str(new)],
                       check=True)
        _write_report(root, 'gap_demo')
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))

    assert sig == EXIT
    assert new.exists()
    assert 'fix: gap_demo' not in _git_log_names(root)
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'open'


def test_preexisting_untracked_test_is_preserved_and_not_committed(
        flow_env, monkeypatch):
    """A test file that was already untracked BEFORE the attempt is not
    this attempt's product: the normal src/-only fix must complete, and
    the pre-existing file must stay byte-identical, untracked, and out of
    every commit."""
    ctx, root = flow_env
    pre = root / 'tests' / 'e2e_single' / 'gap_existing.f90'
    pre.parent.mkdir(parents=True, exist_ok=True)
    pre.write_text('* someone else untracked\n')

    def fake(prompt, label, root_, agent=None, continue_session=False,
             log_path=None):
        (root / 'src' / 'passes' / 'a.py').write_text('fixed')
        _write_report(root, 'gap_demo')
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))

    assert sig != ABORT
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'done'
    assert 'fix: gap_demo' in _git_log_names(root)
    assert pre.read_text() == '* someone else untracked\n'
    assert 'gap_existing.f90' not in _git_log_names(root)
    assert 'gap_existing.f90' in _git_status(root)


def test_verify_only_with_new_test_still_stops(flow_env, monkeypatch):
    """``conclusion=fixed`` with an empty files_changed marks a verify-only
    run — a shortcut that normally bypasses the src/ guard.  It must NOT
    bypass the new-test guard: a fresh test file left by the agent still
    stops the round."""
    ctx, root = flow_env
    new = root / 'tests' / 'e2e_single' / 'gap_generated.f90'

    def fake(prompt, label, root_, agent=None, continue_session=False,
             log_path=None):
        new.parent.mkdir(parents=True, exist_ok=True)
        new.write_text('program p\nend program\n')
        _write_report_raw(root, {
            'schema_version': 1, 'id': 'gap_demo', 'conclusion': 'fixed',
            'root_cause': 'r', 'files_changed': [],
            'verification': [{'command': 'c', 'result': 'pass'}]})
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))

    assert sig == EXIT
    assert new.exists()
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'open'


def test_prematurely_done_with_new_test_reopens(flow_env, monkeypatch):
    """If the agent's own test.py run moved the entry to done but left a
    new test file, the round stops AND the entry is reopened — it must not
    stay ``done`` with an orphaned variant nobody collected."""
    ctx, root = flow_env
    new = root / 'tests' / 'e2e_single' / 'gap_generated.f90'

    def fake(prompt, label, root_, agent=None, continue_session=False,
             log_path=None):
        (root / 'src' / 'passes' / 'a.py').write_text('fixed')
        new.parent.mkdir(parents=True, exist_ok=True)
        new.write_text('program p\nend program\n')
        todo_v2.mark_done(root / '.alforce/state.db', 'gap_demo')
        _write_report(root, 'gap_demo')
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))

    assert sig == EXIT
    assert new.exists()
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'open'


def test_unit_kind_dispatch(flow_env):
    ctx, root = flow_env
    # replace the entry kind with unit
    entries = todo_v2.parse(root / '.alforce/state.db')
    entries[0].kind = 'unit'
    todo_v2.write(root / '.alforce/state.db', entries)
    _write_report(root, 'gap_demo')
    f = root / 'src' / 'passes' / 'a.py'
    f.write_text('fixed')
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig != ABORT
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'done'


def test_unit_pytest_dispatches_by_test_not_id(flow_env, monkeypatch):
    """unit_pytest must run the REAL unit test file, not the (possibly
    suffixed) todo id.  et_commit suffixes the id on a todo collision
    (gap_xxx_2) while `test` stays the real name; dispatching by id would
    pytest a nonexistent tests/unit/<id>.py and never pass."""
    ctx, root = flow_env
    entries = todo_v2.parse(root / '.alforce/state.db')
    entries[0].id = 'test_gap_abc_2'     # collision-suffixed id
    entries[0].test = 'test_gap_abc'     # real unit test file name
    entries[0].kind = 'unit'
    todo_v2.write(root / '.alforce/state.db', entries)
    # only the real unit test file exists on disk
    (root / 'tests' / 'unit').mkdir(parents=True, exist_ok=True)
    real = root / 'tests' / 'unit' / 'test_gap_abc.py'
    real.write_text('assert False')
    seen = []
    monkeypatch.setattr(verify, 'verify_unit_test_passes',
                        lambda path: (seen.append(path), True)[1])
    ctx.entry = entries[0]
    sig = tdd_mods.unit_pytest(ctx)
    assert sig == NEXT            # verified against the real file → passes
    assert seen == [real]         # never touched the nonexistent _2 file


def test_full_regression_syncs_todo(tmp_project, monkeypatch):
    """Full-regression results reconcile .alforce/state.db: an entry that PASSes
    on all configs moves to done, one with any failing config stays open.
    This is exactly the "fixed stem lands in done on the next test.py
    update" mechanism (gap_dschk_2 case): verification output drives the
    todo table, so a green entry is never re-dispatched."""
    from edd import verify
    from edd import runner as runner_mod
    tp = tmp_project / '.alforce/state.db'
    todo_v2.write(tp, todo_v2.generate(
        {'gap_passed': {'configs': ['i4_gfortran'], 'fail_type': 'BUILD_FAIL',
                        'kind': 'e2e_single'},
         'gap_still_fails': {'configs': ['i4_gfortran'],
                             'fail_type': 'BUILD_FAIL', 'kind': 'e2e_single'}},
        [], None))
    results = []
    for fc, i8 in (('gfortran', False), ('gfortran', True),
                   ('ifort', False), ('ifort', True)):
        results.append(runner_mod.RunResult('gap_passed', fc, i8,
                                            runner_mod.PASS))
        results.append(runner_mod.RunResult(
            'gap_still_fails', fc, i8,
            runner_mod.DIFF if (fc, i8) == ('gfortran', False)
            else runner_mod.PASS))
    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: [])
    monkeypatch.setattr(runner_mod, 'load_blacklist', lambda: {})
    verify.sync_todo_v2_from_results(results, todo_path=tp)
    by_id = {e.id: e for e in todo_v2.parse(tp)}
    assert by_id['gap_passed'].status == 'done'
    assert by_id['gap_still_fails'].status == 'open'


def test_full_regression_unrelated_open_failure_does_not_retry(
        tmp_project, monkeypatch):
    """The full-regression gate must not spin forever when OTHER open
    entries still fail: only regressions on already-fixed entries block.
    The verified entry goes done after ONE agent pass; the unrelated open
    entry stays open for the next TDD iteration."""
    from edd import verify
    from edd import runner as runner_mod
    (tmp_project / 'config.json').write_text(json.dumps(
        {'prompt': {'tdd': ['x {first_todo}']}}))
    f = tmp_project / 'src' / 'passes' / 'a.py'
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text('original')
    subprocess.run(['git', '-C', str(tmp_project), 'add', '-A'], check=True)
    subprocess.run(['git', '-C', str(tmp_project), 'commit', '-qm', 'base'],
                   check=True)
    tp = tmp_project / '.alforce/state.db'
    todo_v2.write(tp, todo_v2.generate(
        {'gap_demo': {'configs': ['i4_gfortran'], 'fail_type': 'BUILD_FAIL',
                      'kind': 'e2e_single'},
         'gap_other': {'configs': ['i4_gfortran'], 'fail_type': 'BUILD_FAIL',
                       'kind': 'e2e_single'}},
        [], None))

    class Args:
        agent = None
        max_iterations = 100
        entry = 'gap_demo'   # --entry 聚焦模式(独立调试用,edd fix 已不用)
        jobs = 4
    ctx = FlowCtx(args=Args(), root=tmp_project, todo_path=tp)

    # 与 tdd_loop.py --entry 的 focus flow 一致:循环处理指定条目直到 done,
    # 其他 open 条目失败不影响本次(gap_demo 一次通过 → 循环退出)
    focus_flow = ['todo_parse',
                  {'loop': 'focus_loop',
                   'cond': tdd_mods.focus_still_open,
                   'max_iter': 10,
                   'body': [
                       'todo_focus_entry',
                       'agent_tdd_task',
                       'check_new_tests',
                       'check_report_contract',
                       'check_git_guard',
                       {'branch': 'verify_kind',
                        'selector': tdd_mods.entry_kind,
                        'cases': {'unit': ['unit_pytest'],
                                  'default': ['verify_regression']}},
                       'verify_full_regression',
                       'commit_src',
                   ]}]

    calls = {'n': 0}
    def fake_agent_run(prompt, label, root, agent=None, continue_session=False,
                       log_path=None):
        calls['n'] += 1
        (root / 'src' / 'passes' / 'a.py').write_text('fixed')
        p = report_mod.report_path(root, 'gap_demo')
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({'schema_version': 1, 'id': 'gap_demo',
                                 'conclusion': 'fixed', 'root_cause': 'r',
                                 'files_changed': ['src/passes/a.py'],
                                 'verification': [{'command': 'x',
                                                   'result': 'pass'}]}))
        return 0

    def fake_run_all(tests, jobs=16, fc=None, int8=None):
        if isinstance(tests, str):
            tests = [tests]
        tests = list(tests) if tests is not None else ['gap_demo', 'gap_other']
        results = []
        for t in tests:
            for fc_, i8 in (('gfortran', False), ('gfortran', True),
                            ('ifort', False), ('ifort', True)):
                status = runner_mod.PASS
                if t == 'gap_other' and (fc_, i8) == ('gfortran', False):
                    status = runner_mod.BUILD_FAIL  # unrelated open entry
                results.append(runner_mod.RunResult(t, fc_, i8, status))
        return results

    with monkeypatch.context() as m:
        m.setattr(agent_mod, 'run', fake_agent_run)
        m.setattr(verify, 'runner', runner_mod)
        m.setattr(runner_mod, 'run_all', fake_run_all)
        m.setattr(runner_mod, 'save_results', lambda *a, **k: None)
        m.setattr(runner_mod, 'discover_tests', lambda: [])
        m.setattr(runner_mod, 'load_blacklist', lambda: {})
        m.setattr(verify, 'PROJECT_ROOT', tmp_project)
        sig = run_flow(ctx, focus_flow)

    by_id = {e.id: e for e in todo_v2.parse(tp)}
    assert sig != ABORT
    assert calls['n'] == 1, \
        f"agent 应只跑 1 次（其他 open 条目失败不得触发重试）, 实际 {calls['n']}"
    assert by_id['gap_demo'].status == 'done'
    assert by_id['gap_other'].status == 'open'  # 留给下一轮 TDD


def test_build_task_uses_config_template(tmp_path):
    """The TDD task is the user-owned config.json prompt.tdd template,
    filled with {first_todo} — no invented content, no gap-extraction
    fields beyond what the template itself requests.  The report contract
    lives IN the template ({{ }} escaped for .format)."""
    from edd import tdd as tdd_mod
    (tmp_path / 'config.json').write_text(json.dumps(
        {'prompt': {'tdd': ['处理问题: {first_todo}',
                            '## 报告契约 {{"schema_version": 1}}']}}))
    entry = todo_v2.Entry(id='gap_x', status='open', kind='e2e_single',
                          test='gap_x', fail_type='BUILD_FAIL',
                          configs=['i4_gfortran'])
    task = tdd_mod.build_task(entry, tmp_path)
    # semantic anchors: the entry's id, failure type and config are
    # injected into the task — not the prompt's bracket layout
    assert 'gap_x' in task and 'BUILD_FAIL' in task and 'i4_gfortran' in task
    assert '"schema_version": 1' in task  # contract from the template


def test_missing_report_polluted_entry_still_commits(flow_env, monkeypatch):
    """A pre-gate check failure must re-open an entry the agent's own
    ``test.py`` run flipped to ``done``.

    The agent is allowed to run test.py while fixing; that run's
    incremental sync can mark the entry done before the flow's
    full-regression gate.  If a pre-gate check (here: the report
    contract) then fails and the flow returns RETRY without re-opening,
    the loop re-reads the table, sees the entry already done, and EXITs —
    skipping commit_src and leaving src/ dirty (the bmgtns incident).
    Re-opening forces the retry to re-select the entry so the flow reaches
    commit_src.
    """
    ctx, root = flow_env
    calls = {'n': 0}

    def fake(prompt, label, root_, agent=None, continue_session=False,
             log_path=None):
        calls['n'] += 1
        (root / 'src' / 'passes' / 'a.py').write_text('fixed')
        # Side effect of the agent running test.py: incremental sync
        # flips the entry to done.
        todo_v2.mark_done(root / '.alforce/state.db', 'gap_demo')
        if calls['n'] >= 2:
            _write_report(root, 'gap_demo')   # only the 2nd pass reports
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig != ABORT
    # The fix must have been committed; otherwise src/ stays dirty.
    out = subprocess.run(['git', '-C', str(root), 'log', '--oneline'],
                         capture_output=True, text=True).stdout
    assert 'fix: gap_demo' in out
    status = subprocess.run(['git', '-C', str(root), 'status', '--porcelain'],
                            capture_output=True, text=True).stdout
    assert not any(line.strip().startswith('src/') for line in status.splitlines())


def test_need_help_with_staged_new_test_stops_before_commit(flow_env,
                                                            monkeypatch):
    """A need_help report with dirty src/ AND a freshly staged new test must
    NOT reach the need_help src/ commit or dispatch the repair agent: the
    new-test guard runs right after the agent, ahead of check_report_contract.
    Before the guard was moved, check_report_contract committed the dirty
    src/ (and a bare ``git commit`` would take the whole index, sweeping the
    staged test in) and dispatched repair before the guard ever ran."""
    ctx, root = flow_env
    new = root / 'tests' / 'e2e_single' / 'gap_generated.f90'
    calls = []
    committed = []

    from edd import tdd as tdd_mod
    monkeypatch.setattr(tdd_mod, 'git_commit',
                        lambda *a, **k: committed.append(a) or (0, 'ok'))

    def fake(prompt, label, root_, agent=None, continue_session=False,
             log_path=None):
        calls.append(label)
        (root / 'src' / 'passes' / 'a.py').write_text('real src fix')
        new.parent.mkdir(parents=True, exist_ok=True)
        new.write_text('program p\nend program\n')
        subprocess.run(['git', '-C', str(root), 'add', '--', str(new)],
                       check=True)
        _write_report(root, 'gap_demo', conclusion='need_help')
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))

    assert sig == EXIT
    # No commit happened (neither the need_help _commit_src nor a src commit)
    assert committed == []
    # Only the fixer ran — the repair agent was never dispatched
    assert calls == ['tdd fix gap_demo']
    # The staged test is preserved, not committed, entry stays open
    assert new.exists()
    assert 'gap_generated.f90' in _git_status(root)
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'open'


def test_need_help_with_am_new_test_stops_before_commit(flow_env,
                                                        monkeypatch):
    """A new test that the agent ``git add``-ed and THEN edited is porcelain
    ``AM`` (index A, worktree M).  It is still this attempt's new test — the
    worktree M must not mask the index A — so the round must stop before the
    need_help src/ commit and repair dispatch, keep the file, and leave the
    entry open.  Before the fix ``git_status`` filed AM under modified only,
    the new-test guard missed it, and the need_help path committed + repaired.
    """
    ctx, root = flow_env
    new = root / 'tests' / 'e2e_single' / 'gap_generated.f90'
    calls = []
    committed = []

    from edd import tdd as tdd_mod
    monkeypatch.setattr(tdd_mod, 'git_commit',
                        lambda *a, **k: committed.append(a) or (0, 'ok'))

    def fake(prompt, label, root_, agent=None, continue_session=False,
             log_path=None):
        calls.append(label)
        (root / 'src' / 'passes' / 'a.py').write_text('real src fix')
        new.parent.mkdir(parents=True, exist_ok=True)
        new.write_text('program p\nend program\n')
        subprocess.run(['git', '-C', str(root), 'add', '--', str(new)],
                       check=True)
        new.write_text('program p\n  ! edited after add\nend program\n')
        _write_report(root, 'gap_demo', conclusion='need_help')
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))

    # porcelain really is AM for this file
    assert 'AM ' in _git_status(root) and 'gap_generated.f90' in _git_status(root)
    assert sig == EXIT
    assert committed == []                       # no commit (need_help or src)
    assert calls == ['tdd fix gap_demo']         # repair agent never dispatched
    assert new.exists()                          # file preserved
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'open'


def test_new_test_with_non_ascii_name_is_detected(flow_env, monkeypatch):
    """A new test whose path has non-ASCII bytes must still be caught.  With
    core.quotePath the porcelain line is quoted (`"tests/...\\346..."`) and a
    naive parser's startswith('tests/') misses it; reading `-z` (raw) fixes
    that.  This exercises check_new_tests on the exact shape."""
    ctx, root = flow_env
    new = root / 'tests' / 'e2e_single' / 'gap_数组.f90'

    def fake(prompt, label, root_, agent=None, continue_session=False,
             log_path=None):
        (root / 'src' / 'passes' / 'a.py').write_text('fixed')
        new.parent.mkdir(parents=True, exist_ok=True)
        new.write_text('program p\nend program\n')
        _write_report(root, 'gap_demo')
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake)
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig == EXIT
    assert new.exists()
    assert todo_v2.parse(root / '.alforce/state.db')[0].status == 'open'
    assert 'fix: gap_demo' not in _git_log_names(root)
