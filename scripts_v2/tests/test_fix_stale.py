"""Fix intake and no-gap rechecks use conversion evidence, not stale requests."""
import asyncio
from types import SimpleNamespace

import pytest

from edd import state as st
from edd.store import Store
from orch import fix_activities as acts
from orch import fix_workflow as wfmod
from orch.fix_types import (
    ACT_ET_AGENT, ACT_ET_VERIFY_STRUCTURE, ACT_FIX_BEGIN,
    EtAgentResult, EtVerifyStructureInput, FixBeginInput,
    FixFinalizeStemInput, FixWorkflowInput,
)
from test_fix_workflow import _init_fix_repo


@pytest.fixture
def fix_case(tmp_path):
    root, cfg = _init_fix_repo(tmp_path / 'repo')
    db = root / '.alforce/state.db'
    key = 'nested/src/foo.F90'
    cpp = root / 'build_demo/cpp_candidates/nested/src/foo.cpp'
    cpp.parent.mkdir(parents=True)
    return root, cfg, db, key, cpp


def begin(case, **kw):
    root, cfg, db, key, _ = case
    return acts.u_fix_begin(FixBeginInput(
        repo_root=str(root), config_path=str(cfg), db_path=str(db),
        corpus='demo', key=key, stem='foo.F90', **kw,
    ))


def test_stale_conversion_does_not_spend_exhausted_budget(fix_case):
    root, cfg, db, key, cpp = fix_case
    cpp.write_text('void foo() {}\n')
    with Store(db) as s:
        s.stems.set_status('demo', key, st.STATE_F2C_FAIL)
        for _ in range(3):
            s.stems.bump_fix_attempt('demo', key)
    result = begin(fix_case, fail_status=st.STATE_F2C_FAIL)
    assert result.failure_stale
    assert not result.budget_exhausted
    with Store(db) as s:
        assert s.stems.get_fix_attempt('demo', key) == 3
        assert s.stems.get('demo', key)['status'] == st.STATE_F2C_FAIL


@pytest.mark.parametrize('fail_status,baseline,artifact', [
    ('F2C_FAIL', False, '// Fallback stub\n'),
    ('F2C_FAIL', False, None),
    ('BUILD_FAIL', False, 'void foo() {}\n'),
    ('DIFF', False, 'void foo() {}\n'),
    ('F2C_FAIL', True, 'void foo() {}\n'),
])
def test_real_or_unverified_failure_still_spends_attempt(fix_case, fail_status, baseline, artifact):
    _, _, db, key, cpp = fix_case
    if artifact is not None:
        cpp.write_text(artifact)
    with Store(db) as s:
        s.stems.set_status('demo', key, st.STATE_PASS)
    result = begin(fix_case, fail_status=fail_status, baseline=baseline)
    assert not result.failure_stale
    assert result.fix_attempt == 1


def test_no_gap_rechecks_conversion_evidence(fix_case):
    root, cfg, db, key, cpp = fix_case
    begin(fix_case, fail_status=st.STATE_F2C_FAIL)
    cpp.write_text('void foo() {}\n')
    result = acts.u_et_verify_structure(EtVerifyStructureInput(
        repo_root=str(root), config_path=str(cfg), db_path=str(db),
        corpus='demo', key=key, fail_status=st.STATE_F2C_FAIL,
    ))
    assert result.failure_stale
    assert not result.ok
    assert result.et_tests == {}


@pytest.mark.parametrize('stale_at', ['begin', 'structure'])
def test_stale_workflow_exits_without_retry_or_tdd(monkeypatch, stale_at):
    from orch.fix_types import FixBeginResult, EtVerifyStructureResult
    monkeypatch.setattr(wfmod.workflow, 'info', lambda: SimpleNamespace(workflow_id='fix-test'))
    wf = wfmod.FixWorkflow()
    calls = []

    async def run_act(name, inp, result_type, **kw):
        calls.append(name)
        if name == ACT_FIX_BEGIN:
            return FixBeginResult(failure_stale=stale_at == 'begin')
        if name == ACT_ET_AGENT:
            return EtAgentResult(ok=True)
        if name == ACT_ET_VERIFY_STRUCTURE:
            assert inp.fail_status == 'F2C_FAIL'
            return EtVerifyStructureResult(failure_stale=True)
        raise AssertionError(name)

    monkeypatch.setattr(wf, '_run_act', run_act)
    result = asyncio.run(wf.run(FixWorkflowInput(fail_status='F2C_FAIL')))
    assert result.fix_outcome == 'stale'
    assert not result.reconverted
    assert calls == ([ACT_FIX_BEGIN] if stale_at == 'begin' else [
        ACT_FIX_BEGIN, ACT_ET_AGENT, ACT_ET_VERIFY_STRUCTURE,
    ])


def test_finalize_removes_flat_and_nested_objects(fix_case):
    root, cfg, db, key, _ = fix_case
    curr = root / 'build_demo/curr'
    paths = [curr / 'foo.o', curr / 'CMakeFiles/lib.dir/foo.cpp.o']
    unrelated = curr / 'bar.o'
    for path in paths + [unrelated]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'object')
    acts.u_fix_finalize_stem(FixFinalizeStemInput(
        repo_root=str(root), config_path=str(cfg), db_path=str(db),
        corpus='demo', key=key, fail_status='BUILD_FAIL',
    ))
    assert all(not path.exists() for path in paths)
    assert unrelated.exists()


@pytest.mark.parametrize('fail_status,baseline,artifact', [
    ('F2C_FAIL', False, None),
    ('F2C_FAIL', False, '// Fallback stub\n'),
    ('BUILD_FAIL', False, 'void foo() {}\n'),
    ('DIFF', False, 'void foo() {}\n'),
    ('F2C_FAIL', True, 'void foo() {}\n'),
])
def test_no_gap_preserves_unresolved_failure(fix_case, fail_status, baseline, artifact):
    root, cfg, db, key, cpp = fix_case
    if artifact:
        cpp.write_text(artifact)
    result = acts.u_et_verify_structure(EtVerifyStructureInput(
        repo_root=str(root), config_path=str(cfg), db_path=str(db),
        corpus='demo', key=key, fail_status=fail_status, baseline=baseline,
    ))
    assert not result.failure_stale
    assert not result.ok
    assert result.reason == 'no gap test files found under tests/'


def test_stale_conversion_does_not_skip_committed_gap_recovery(monkeypatch):
    from orch.fix_types import ACT_ET_COMMIT_GAP, FixBeginResult
    monkeypatch.setattr(wfmod.workflow, 'info', lambda: SimpleNamespace(workflow_id='fix-test'))
    wf = wfmod.FixWorkflow()

    async def run_act(name, inp, result_type, **kw):
        if name == ACT_FIX_BEGIN:
            return FixBeginResult(failure_stale=True, et_already_committed=True)
        assert name == ACT_ET_COMMIT_GAP
        raise RuntimeError('reached committed gap recovery')

    monkeypatch.setattr(wf, '_run_act', run_act)
    with pytest.raises(RuntimeError, match='reached committed gap recovery'):
        asyncio.run(wf.run(FixWorkflowInput(fail_status='F2C_FAIL')))


def test_replayed_begin_rechecks_conversion(fix_case):
    _, _, db, key, cpp = fix_case
    with Store(db) as s:
        s.stems.set_status('demo', key, st.STATE_F2C_FAIL)
    assert not begin(fix_case, fail_status=st.STATE_F2C_FAIL).failure_stale
    cpp.write_text('void foo() {}\n')
    replayed = begin(fix_case, fail_status=st.STATE_F2C_FAIL)
    assert replayed.skipped and replayed.failure_stale
    with Store(db) as s:
        assert s.stems.get_fix_attempt('demo', key) == 1


def test_append_only_units_preserve_failed_attempt_history_on_resume(fix_case, monkeypatch):
    from edd import agent as agent_mod
    from orch import unit as unit_mod
    from orch.fix_types import EtAgentInput

    root, cfg, db, key, _cpp = fix_case
    with Store(db) as s:
        s.stems.set_status('demo', key, st.STATE_F2C_FAIL)

    meta = [('fix-old', 'r-old', 1)]
    monkeypatch.setattr(acts, '_activity_meta', lambda: meta[0])
    monkeypatch.setattr(unit_mod, '_activity_meta', lambda: meta[0])

    first = begin(
        fix_case,
        fail_status=st.STATE_F2C_FAIL,
        parent_workflow_id='edd-old',
        parent_unit_key='edd:convert:old',
        stage='convert',
    )
    assert not first.skipped and first.fix_attempt == 1

    monkeypatch.setattr(agent_mod, 'run', lambda *a, **kw: 1)
    acts.u_et_agent(EtAgentInput(
        repo_root=str(root), config_path=str(cfg), db_path=str(db),
        corpus='demo', key=key, stem='foo.F90', verify_attempt=1,
        parent_workflow_id='edd-old', parent_unit_key='edd:convert:old', stage='convert',
    ))

    meta[0] = ('fix-new', 'r-new', 1)
    resumed = begin(
        fix_case,
        fail_status=st.STATE_F2C_FAIL,
        parent_workflow_id='edd-new',
        parent_unit_key='edd:convert:new',
        stage='convert',
    )
    assert resumed.skipped and resumed.fix_attempt == 1

    monkeypatch.setattr(agent_mod, 'run', lambda *a, **kw: 0)
    acts.u_et_agent(EtAgentInput(
        repo_root=str(root), config_path=str(cfg), db_path=str(db),
        corpus='demo', key=key, stem='foo.F90', verify_attempt=1,
        parent_workflow_id='edd-new', parent_unit_key='edd:convert:new', stage='convert',
    ))

    with Store(db) as s:
        assert s.stems.get_fix_attempt('demo', key) == 1
        rows = s.conn.execute(
            'SELECT workflow_id, status FROM units WHERE unit_key = ? ORDER BY id ASC',
            (f'fix:et_agent:demo:{key}:1:1',),
        ).fetchall()
        assert [(r['workflow_id'], r['status']) for r in rows] == [
            ('fix-old', 'failed'),
            ('fix-new', 'completed'),
        ]


def test_agent_activities_disable_blind_run_unit_heartbeat_loop(fix_case, monkeypatch):
    from orch import tdd_activities as tdd_acts
    from orch.fix_types import EtAgentInput
    from orch.tdd_types import TddFixInput, TddRepairInput
    from orch.unit import UnitResult

    root, cfg, db, key, _ = fix_case
    seen: list[tuple[str, float]] = []

    def fake_run_unit(uk, fn, *, kind='', heartbeat_interval_s=15.0, **kw):
        seen.append((kind, heartbeat_interval_s))
        return UnitResult(unit_key=uk, status='completed', data={})

    monkeypatch.setattr(acts, 'run_unit', fake_run_unit)
    monkeypatch.setattr(tdd_acts, 'run_unit', fake_run_unit)

    acts.u_et_agent(EtAgentInput(
        repo_root=str(root), config_path=str(cfg), db_path=str(db),
        corpus='demo', key=key, stem='foo.F90',
    ))
    tdd_acts.u_tdd_agent_fix(TddFixInput(
        repo_root=str(root), db_path=str(db), entry_id='gap_demo', attempt=1, corpus='demo',
    ))
    tdd_acts.u_tdd_repair_test(TddRepairInput(
        repo_root=str(root), db_path=str(db), entry_id='gap_demo', attempt=1, corpus='demo',
    ))

    assert seen == [
        ('et_agent', 0),
        ('tdd_agent_fix', 0),
        ('tdd_repair_test', 0),
    ]
