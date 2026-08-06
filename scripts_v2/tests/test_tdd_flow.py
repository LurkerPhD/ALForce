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
from edd import report as report_mod  # noqa: E402
from edd import todo_v2  # noqa: E402
from edd import verify  # noqa: E402
from edd.mod import ABORT, EXIT, FlowCtx, run_flow  # noqa: E402
from edd.modules import tdd_mods  # noqa: E402


@pytest.fixture
def flow_env(tmp_project, fake_args, monkeypatch):
    """A scratch git repo with one committed file, an open todo entry,
    and all heavy gates mocked."""
    monkeypatch.setattr(agent_mod, 'run', lambda *a, **k: 0)
    monkeypatch.setattr(verify, 'verify_regression', lambda *a, **k: True)
    monkeypatch.setattr(verify, 'run_full_regression', lambda *a, **k: True)
    monkeypatch.setattr(verify, 'verify_unit_test_fails', lambda *a, **k: False)

    (tmp_project / 'src').mkdir()
    f = tmp_project / 'src' / 'passes' / 'a.py'
    f.parent.mkdir(parents=True)
    f.write_text('original')
    # minimal user-owned prompt template (real flow reads config.json)
    (tmp_project / 'config.json').write_text(json.dumps(
        {'prompt': {'tdd': ['处理问题: {first_todo}，流程为（严格按照该顺序执行）：',
                            '1. 只允许修改 src/']}}))
    subprocess.run(['git', '-C', str(tmp_project), 'add', '-A'], check=True)
    subprocess.run(['git', '-C', str(tmp_project), 'commit', '-qm', 'base'],
                   check=True)

    entries = todo_v2.generate(
        {'gap_demo': {'configs': ['i8_gfortran'], 'fail_type': 'BUILD_FAIL',
                      'kind': 'e2e_single'}}, [], None)
    todo_path = tmp_project / 'todo_v2.md'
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


def test_focus_entry_not_found(flow_env):
    ctx, _ = flow_env
    ctx.args.entry = 'no_such'
    sig = run_flow(ctx, ['todo_parse', 'todo_focus_entry'])
    assert sig == ABORT


def test_focus_entry_done_skips(flow_env):
    ctx, root = flow_env
    todo_v2.mark_done(root / 'todo_v2.md', 'gap_demo')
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
    entries = todo_v2.parse(root / 'todo_v2.md')
    assert entries[0].status == 'done'
    # committed by the flow; only src/ must be clean (tdd_log/ and
    # todo_v2.md are expected flow artifacts, untracked by design)
    out = subprocess.run(['git', '-C', str(root), 'log', '--oneline'],
                         capture_output=True, text=True).stdout
    assert 'fix: gap_demo' in out
    status = subprocess.run(['git', '-C', str(root), 'status', '--porcelain'],
                            capture_output=True, text=True).stdout
    assert not any(l.strip().startswith('src/') for l in status.splitlines())


def test_missing_report_retries_then_skip(flow_env):
    ctx, root = flow_env
    ctx.args.max_entry_attempts = 2
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig != ABORT
    entries = todo_v2.parse(root / 'todo_v2.md')
    assert entries[0].status == 'skip'   # retries exhausted
    assert entries[0].retries == 2


def test_agent_failure_bumps_retries(flow_env, monkeypatch):
    ctx, root = flow_env
    monkeypatch.setattr(agent_mod, 'run', lambda *a, **k: 1)
    ctx.args.max_entry_attempts = 2
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig != ABORT
    entries = todo_v2.parse(root / 'todo_v2.md')
    assert entries[0].status == 'skip'


def test_bad_report_conclusion_not_committed(flow_env):
    ctx, root = flow_env
    _write_report(root, 'gap_demo', conclusion='need_help')
    f = root / 'src' / 'passes' / 'a.py'
    f.write_text('fixed')
    run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    entries = todo_v2.parse(root / 'todo_v2.md')
    # contract failure retries; attempts exhausted → skip (never done, never committed)
    assert entries[0].status == 'skip'
    assert 'fix: gap_demo' not in subprocess.run(
        ['git', '-C', str(root), 'log', '--oneline'],
        capture_output=True, text=True).stdout


def test_out_of_scope_files_rejected(flow_env):
    ctx, root = flow_env
    _write_report(root, 'gap_demo', files=['tests/evil.f'])
    f = root / 'src' / 'passes' / 'a.py'
    f.write_text('fixed')
    run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    entries = todo_v2.parse(root / 'todo_v2.md')
    assert entries[0].status == 'skip'   # out-of-scope report never commits


def test_unit_kind_dispatch(flow_env):
    ctx, root = flow_env
    # replace the entry kind with unit
    entries = todo_v2.parse(root / 'todo_v2.md')
    entries[0].kind = 'unit'
    todo_v2.write(root / 'todo_v2.md', entries)
    _write_report(root, 'gap_demo')
    f = root / 'src' / 'passes' / 'a.py'
    f.write_text('fixed')
    sig = run_flow(ctx, tdd_mods.tdd_flow(ctx.args))
    assert sig != ABORT
    assert todo_v2.parse(root / 'todo_v2.md')[0].status == 'done'


def test_todo_parse_format_error_aborts(flow_env):
    ctx, root = flow_env
    (root / 'todo_v2.md').write_text('### broken\n\nno yaml\n')
    sig = run_flow(ctx, ['todo_parse'])
    assert sig == ABORT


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
    assert '处理问题: gap_x [BUILD_FAIL: i4_gfortran]' in task
    assert '"schema_version": 1' in task  # contract from the template
