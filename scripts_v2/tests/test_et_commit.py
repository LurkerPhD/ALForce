"""et_commit registration tests: a gap test file is globally unique
(tests/e2e_single/gap_foo.f can exist at most once), so a same-id todo
entry necessarily refers to the same file.  Registration must OVERWRITE
the existing entry instead of creating a suffixed second record
(gap_foo_2): a suffixed id is not a real suite name, incremental sync
drops it by id (apply_incremental_results filters by id) and
et_verify_tdd (which looks up ctx.et_entry_id) then finds nothing — the
"todo entry gap_blockdata_multi_common_2 not marked done after tdd"
incident.
"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import todo_v2  # noqa: E402
from edd.mod import FlowCtx, NEXT  # noqa: E402
from edd.modules import error_to_test_mods as et  # noqa: E402


def _run_et_commit(tmp_project, monkeypatch):
    """Execute et_commit with git/archive mocked; returns ctx."""
    monkeypatch.setattr(et, 'PROJECT_ROOT', tmp_project)
    monkeypatch.setattr(et, 'git_config_user_name', lambda *a: 'tester')
    from git_utils import git_commit
    monkeypatch.setattr(sys.modules['git_utils'], 'git_commit',
                        lambda *a, **k: (0, 'ok'))
    monkeypatch.setattr(et.gap_mod, 'archive_et_reports',
                        lambda *a, **k: [])
    ctx = FlowCtx(args=fake_args(), root=tmp_project,
                  todo_path=tmp_project / 'todo_v2.yml')
    ctx.et_tests = {'e2e_single': {'gap_foo':
                                   'tests/e2e_single/gap_foo.f'}}
    ctx.stem = 'mis/foo'
    ctx.fail_status = 'DIFF'
    assert et.et_commit(ctx) == NEXT
    return ctx


class fake_args:
    agent = None


def test_registers_when_id_absent(tmp_project, monkeypatch):
    ctx = _run_et_commit(tmp_project, monkeypatch)
    entries = todo_v2.parse(tmp_project / 'todo_v2.yml')
    assert [e.id for e in entries] == ['gap_foo']
    assert entries[0].status == 'open'
    assert entries[0].fail_type == 'DIFF'
    assert ctx.et_entry_id == 'gap_foo'


def test_overwrites_existing_done_entry(tmp_project, monkeypatch):
    """An existing done entry for the same test is the SAME file — the
    new extraction overwrites it (reopens with fresh failure state),
    never creating a suffixed second record."""
    todo_v2.write(tmp_project / 'todo_v2.yml', [todo_v2.Entry(
        id='gap_foo', status='done', kind='e2e_single',
        fail_type='OTHER')])
    ctx = _run_et_commit(tmp_project, monkeypatch)
    entries = todo_v2.parse(tmp_project / 'todo_v2.yml')
    assert [e.id for e in entries] == ['gap_foo']     # no gap_foo_2
    assert entries[0].status == 'open'                # reopened
    assert entries[0].fail_type == 'DIFF'             # fresh failure
    assert entries[0].stem == 'mis/foo'
    assert ctx.et_entry_id == 'gap_foo'               # et_verify_tdd lookup
