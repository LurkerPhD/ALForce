"""Unit and smoke tests for Store.alerts (v5), monitor, and Supervisor MCP server."""

from __future__ import annotations

import asyncio
import json
import socket
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

_SCRIPTS_V2 = Path(__file__).resolve().parents[1]
_REPO_ROOT = _SCRIPTS_V2.parent
if str(_SCRIPTS_V2) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_V2))

import alforce_cli  # noqa: E402
from edd import mcp_server, monitor, projection, store, supervisor_api, todo_v2  # noqa: E402
from orch import client as orch_client, daemon  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


def test_alerts_dedupe_ack_resolve_and_snapshot(tmp_path: Path) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'

    with store.Store(db_path) as s:
        assert s.meta.schema_version() == store.SCHEMA_VERSION
        assert s.check() == []

        first = s.alerts.upsert_open(
            dedupe_key='heartbeat_stale:u1',
            severity='critical',
            kind='heartbeat_stale',
            corpus='build_demo',
            workflow_id='wf-1',
            run_id='run-1',
            unit_key='u1',
            summary='heartbeat stale 1',
            evidence={'age_s': 400},
            ts='2026-12-15 10:00:00',
        )
        assert first['is_new'] is True
        assert first['corpus'] == 'demo'
        assert first['occurrences'] == 1
        assert first['status'] == 'open'

        second = s.alerts.upsert_open(
            dedupe_key='heartbeat_stale:u1',
            severity='critical',
            kind='heartbeat_stale',
            corpus='demo',
            workflow_id='wf-1',
            run_id='run-1',
            unit_key='u1',
            summary='heartbeat stale 2',
            evidence={'age_s': 450},
            ts='2026-12-15 10:00:30',
        )
        assert second['is_new'] is False
        assert second['id'] == first['id']
        assert second['occurrences'] == 2
        assert second['evidence'] == {'age_s': 450}

        acked = s.alerts.ack(first['id'], note='investigating', ts='2026-12-15 10:01:00')
        assert acked is not None
        assert acked['status'] == 'acked'
        assert acked['evidence']['ack_note'] == 'investigating'

        # Re-upserting while acked still increments existing active alert instead of duplicating.
        third = s.alerts.upsert_open(
            dedupe_key='heartbeat_stale:u1',
            severity='critical',
            kind='heartbeat_stale',
            summary='heartbeat stale 3',
            ts='2026-12-15 10:01:30',
        )
        assert third['is_new'] is False
        assert third['id'] == first['id']
        assert third['occurrences'] == 3

        # Auto-resolve absent transient alert, while leaving non-auto kind open.
        perm = s.alerts.upsert_open(
            dedupe_key='wf_exit:run-0:failed',
            severity='critical',
            kind='workflow_abnormal_exit',
            summary='workflow failed',
            ts='2026-12-15 10:01:35',
        )
        resolved_cnt = s.alerts.resolve_absent_kinds(
            set(),
            auto_resolve_kinds=monitor.AUTO_RESOLVE_KINDS,
            ts='2026-12-15 10:02:00',
        )
        assert resolved_cnt == 1
        assert s.alerts.get(first['id'])['status'] == 'resolved'
        assert s.alerts.get(perm['id'])['status'] == 'open'

        manual = s.alerts.resolve(perm['id'], resolution='requeued', ts='2026-12-15 10:03:00')
        assert manual is not None and manual['status'] == 'resolved'
        assert manual['resolution'] == 'requeued'

    snap = projection.collect_snapshot(db_path)
    assert snap['alerts']['resolved'] == 2
    assert snap['alerts']['open'] == 0


def test_monitor_detects_stale_heartbeat_productivity_and_exit_and_auto_resolves(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    base_ts = datetime(2026, 12, 15, 12, 0, 0).timestamp()
    run_id = '11111111-1111-1111-1111-111111111111'
    wf_id = 'EDD验证并修复-demo-全C++-1215_110000'
    run_finished_id = '22222222-2222-2222-2222-222222222222'
    wf_finished_id = 'EDD验证并修复-demo-全C++-1215_100000'

    with store.Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(tmp_path))
        # Active unit with stale waiting_model heartbeat (> 300s) and another with running_tool <= 900s.
        s.units.start(
            'u_model', workflow_id=wf_id, run_id=run_id, corpus='demo',
            kind='tdd_agent_fix', started='2026-12-15 11:50:00',
        )
        s.events.emit(
            'unit.heartbeat', run_id=run_id, workflow_id=wf_id, unit_key='u_model',
            data={'state': 'waiting_model'}, ts='2026-12-15 11:54:00',
        )
        s.units.start(
            'u_tool', workflow_id=wf_id, run_id=run_id, corpus='demo',
            kind='et_agent', started='2026-12-15 11:45:00',
        )
        s.events.emit(
            'unit.heartbeat', run_id=run_id, workflow_id=wf_id, unit_key='u_tool',
            data={'state': 'running_tool'}, ts='2026-12-15 11:48:00',  # 720s <= 900s -> ok
        )
        # Consecutive empty Fix runs (no et_commit_gap) and 3 consecutive not_passed outcomes.
        for idx in (1, 2):
            f_rid = f'fix-run-{idx}'
            s.units.start(f'fix_begin:{idx}', workflow_id=f'fix-{idx}', run_id=f_rid, corpus='demo', kind='fix_begin', started='2026-12-15 11:10:00')
            s.units.finish(f'fix_begin:{idx}', status='completed', outcome='not_passed', finished='2026-12-15 11:12:00')
        s.units.start('extra_unit', workflow_id='fix-3', run_id='fix-3', corpus='demo', kind='et_agent', started='2026-12-15 11:13:00')
        s.units.finish('extra_unit', status='completed', outcome='not_passed', finished='2026-12-15 11:15:00')

        # Finished top-level workflow without wf_exit / with FAILED status.
        s.units.start(
            f'wf_enter:{run_finished_id}', workflow_id=wf_finished_id,
            run_id=run_finished_id, corpus='demo', kind='wf_enter',
            started='2026-12-15 10:00:00',
        )

    running_rows = [{
        'execution': {'workflowId': wf_id, 'runId': run_id},
        'startTime': datetime.fromtimestamp(base_ts - 3600).astimezone().isoformat(),
    }]
    monkeypatch.setattr(monitor, '_list_running_workflows', lambda _r, _a: (running_rows, None))
    monkeypatch.setattr(
        monitor,
        '_describe_workflow',
        lambda _r, _a, wid, rid=None: {
            'workflowExecutionInfo': {
                'status': 'WORKFLOW_EXECUTION_STATUS_FAILED',
                'startTime': datetime.fromtimestamp(base_ts - 7200).astimezone().isoformat(),
            }
        },
    )
    monkeypatch.setattr(monitor, '_last_fix_or_gap_commit', lambda _r: (int(base_ts - 3000), 'old gap'))
    monkeypatch.setattr(
        monitor.daemon,
        'inspect_daemons',
        lambda **_kw: {'temporal': [{}], 'worker': [{}], 'monitor': [{}], 'mcp': [{}], 'run_wait': [], 'warnings': []},
    )

    sweep1 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=True, now_ts=base_ts)
    kinds1 = {a['kind'] for a in sweep1['upserted']}
    assert 'heartbeat_stale' in kinds1
    assert 'no_effective_output' in kinds1
    assert 'consecutive_empty_fixes' in kinds1
    assert 'consecutive_not_passed' in kinds1
    assert 'workflow_abnormal_exit' in kinds1
    # Ensure u_tool (running_tool 720s <= 900s) did not trigger stale heartbeat
    with store.Store(db_path) as s:
        stale_keys = {a['unit_key'] for a in s.alerts.list(status='active') if a['kind'] == 'heartbeat_stale'}
    assert stale_keys == {'u_model'}

    # Now make u_tool heartbeat > 900s and refresh u_model heartbeat -> u_model auto-resolves!
    with store.Store(db_path) as s:
        s.events.emit(
            'unit.heartbeat', run_id=run_id, workflow_id=wf_id, unit_key='u_model',
            data={'state': 'waiting_model'}, ts='2026-12-15 12:04:30',
        )
    sweep2 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=False, now_ts=base_ts + 300)
    assert sweep2['auto_resolved'] >= 1
    with store.Store(db_path) as s:
        active_alerts = s.alerts.list(status='active')
        stale_keys2 = {a['unit_key'] for a in active_alerts if a['kind'] == 'heartbeat_stale'}
        assert stale_keys2 == {'u_tool'}
        # workflow_abnormal_exit was NOT auto-resolved
        assert any(a['kind'] == 'workflow_abnormal_exit' for a in active_alerts)


def test_mcp_server_lists_and_executes_all_11_tools(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    with store.Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(tmp_path))
        s.units.start(
            'tdd:fix:demo_case:1', workflow_id='wf-demo', run_id='run-demo',
            corpus='demo', stage='convert', kind='tdd_agent_fix', started='2026-12-15 12:00:00',
        )
        s.events.emit(
            'unit.heartbeat', run_id='run-demo', workflow_id='wf-demo',
            unit_key='tdd:fix:demo_case:1', data={'state': 'waiting_model', 'elapsed_s': 12.0},
            ts='2026-12-15 12:00:12',
        )
        s.events.emit(
            'agent.tool_call', run_id='run-demo', workflow_id='wf-demo',
            unit_key='tdd:fix:demo_case:1',
            data={'backend': 'claude', 'tool_name': 'Read', 'tool_input': {'file_path': 'src/x.py'}},
            ts='2026-12-15 12:00:10',
        )
        s.events.emit(
            'agent.usage', run_id='run-demo', workflow_id='wf-demo',
            unit_key='tdd:fix:demo_case:1',
            data={'backend': 'claude', 'usage': {'input_tokens': 100, 'output_tokens': 50, 'total_cost_usd': 0.12}},
            ts='2026-12-15 12:00:15',
        )
        alert = s.alerts.upsert_open(
            dedupe_key='daemon:no_mcp', severity='warning', kind='daemon_unhealthy',
            corpus='demo', workflow_id='wf-demo', unit_key='tdd:fix:demo_case:1',
            summary='missing mcp', ts='2026-12-15 12:00:16',
        )

    monkeypatch.setattr(
        supervisor_api.daemon,
        'inspect_daemons',
        lambda **_kw: {'temporal': [{}], 'worker': [{}], 'monitor': [{}], 'mcp': [{}], 'run_wait': [], 'warnings': []},
    )
    monkeypatch.setattr(supervisor_api, 'is_port_open', lambda _addr, timeout=0.5: True)
    monkeypatch.setattr(
        supervisor_api,
        '_list_temporal_workflows',
        lambda _r, _a, **_kw: ([{'execution': {'workflowId': 'wf-demo', 'runId': 'run-demo'}}], None),
    )

    signals_sent: list[tuple[str, str, str]] = []

    class _DummyHandle:
        def __init__(self, wid: str) -> None:
            self.wid = wid

    async def _fake_connect(_addr: str, namespace: str = 'default') -> Any:
        return SimpleNamespace(get_workflow_handle=lambda wid: _DummyHandle(wid))

    async def _fake_stop(_client: Any, wf_id: str, *, reason: str = '') -> None:
        signals_sent.append(('stop', wf_id, reason))

    async def _fake_abort(_client: Any, wf_id: str, *, reason: str = '') -> None:
        signals_sent.append(('abort', wf_id, reason))

    monkeypatch.setattr(supervisor_api, 'connect_client', _fake_connect)
    monkeypatch.setattr(supervisor_api, 'signal_stop', _fake_stop)
    monkeypatch.setattr(supervisor_api, 'signal_abort', _fake_abort)

    srv = mcp_server.create_mcp_server(_REPO_ROOT, db_path=db_path)

    async def _exercise() -> None:
        tools = await srv.list_tools()
        names = {t.name for t in tools}
        assert names == {
            'get_health', 'get_alerts', 'get_workflow_status', 'get_agent_trace',
            'get_agent_usage', 'get_productivity', 'get_incident_evidence',
            'ack_alert', 'resolve_alert', 'get_issues', 'create_issue',
            'update_issue', 'close_issue', 'stop_workflow', 'abort_workflow',
        }

        def _data(res: Any) -> dict[str, Any]:
            assert res.is_error is False
            return json.loads(res.content[0].text)

        h = _data(await srv.call_tool('get_health', {}))
        assert h['healthy'] is True
        assert h['issues']['total'] == 0

        ci = _data(await srv.call_tool('create_issue', {
            'title': 'High RSS in demo',
            'category': 'memory',
            'severity': 'critical',
            'corpus': 'demo',
            'metric': 'rss=40x',
            'dedupe_key': 'rss:demo',
        }))
        assert ci['ok'] is True and ci['issue']['is_new'] is True
        issue_id = ci['issue']['id']

        gi = _data(await srv.call_tool('get_issues', {'status': 'active', 'corpus': 'demo'}))
        assert gi['count'] == 1 and gi['issues'][0]['id'] == issue_id

        ui = _data(await srv.call_tool('update_issue', {
            'issue_id': issue_id,
            'status': 'reproduced',
            'repro_case': 'tests/e2e_single/gap_demo_rss.f90',
        }))
        assert ui['ok'] is True and ui['issue']['status'] == 'reproduced'

        cl = _data(await srv.call_tool('close_issue', {
            'issue_id': issue_id,
            'status': 'fixed',
            'fix_commit': 'abcdef123',
            'resolution': 'deallocate local allocatables',
        }))
        assert cl['ok'] is True and cl['issue']['status'] == 'fixed'

        al = _data(await srv.call_tool('get_alerts', {'status': 'active'}))
        assert al['count'] == 1

        ws = _data(await srv.call_tool('get_workflow_status', {'corpus': 'demo'}))
        assert len(ws['running_workflows']) == 1

        tr = _data(await srv.call_tool('get_agent_trace', {}))
        assert tr['count'] == 1 and tr['tool_calls'][0]['tool_name'] == 'Read'

        us = _data(await srv.call_tool('get_agent_usage', {'corpus': 'demo'}))
        assert us['count'] == 1 and us['records'][0]['usage']['output_tokens'] == 50

        pr = _data(await srv.call_tool('get_productivity', {'corpus': 'demo', 'hours': 1.0}))
        assert 'todo' in pr

        ev = _data(await srv.call_tool('get_incident_evidence', {'alert_id': alert['id']}))
        assert ev['alert']['id'] == alert['id'] and len(ev['units']) >= 1

        ak = _data(await srv.call_tool('ack_alert', {'alert_id': alert['id'], 'note': 'seen'}))
        assert ak['ok'] is True and ak['alert']['status'] == 'acked'

        rs = _data(await srv.call_tool('resolve_alert', {'alert_id': alert['id'], 'resolution': 'fixed'}))
        assert rs['ok'] is True and rs['alert']['status'] == 'resolved'

        st = _data(await srv.call_tool('stop_workflow', {'workflow_id': 'wf-demo', 'reason': 'pause'}))
        assert st['ok'] is True
        ab = _data(await srv.call_tool('abort_workflow', {'workflow_id': 'wf-demo', 'reason': 'stuck'}))
        assert ab['ok'] is True

    asyncio.run(_exercise())
    assert signals_sent == [('stop', 'wf-demo', 'pause'), ('abort', 'wf-demo', 'stuck')]


def test_mcp_daemon_streamable_http_smoke(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv('ALFORCE_NO_SYSTEMD_SCOPE', '1')
    port = _free_port()
    db_path = tmp_path / '.alforce' / 'state.db'
    pid_file = tmp_path / 'mcp.pid'
    log_file = tmp_path / 'mcp.log'

    rc = alforce_cli.main([
        'mcp',
        '--host', '127.0.0.1',
        '--port', str(port),
        '--path', '/mcp',
        '--daemon',
        '--repo-root', str(_REPO_ROOT),
        '--db', str(db_path),
        '--pid-file', str(pid_file),
        '--log-file', str(log_file),
    ])
    try:
        assert rc == 0
        pid = daemon.read_live_pid(pid_file)
        assert pid is not None
        assert orch_client.is_port_open(f'127.0.0.1:{port}', timeout=1.0)
    finally:
        daemon.stop_pid_file(pid_file, timeout=5.0)
    assert not pid_file.exists()


def test_monitor_ignores_intentional_pause_and_old_completed_runs_for_open_todo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    now_ts = datetime(2026, 12, 16, 1, 35, 0).timestamp()
    old_rid = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
    paused_rid = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb'
    done_rid = 'cccccccc-cccc-cccc-cccc-cccccccccccc'

    with store.Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(tmp_path))
        s.todo.upsert(todo_v2.Entry(id='gap_open_case', status='open', kind='unit', corpus='demo'))

        # Older completed run (4h ago) + latest intentionally paused run.
        s.units.start(f'wf_enter:{old_rid}', workflow_id='wf-old-tdd', run_id=old_rid, kind='wf_enter', started='2026-12-15 21:00:00')
        s.units.start(f'wf_exit:{old_rid}', workflow_id='wf-old-tdd', run_id=old_rid, kind='wf_exit', started='2026-12-15 21:10:00')
        s.units.finish(f'wf_exit:{old_rid}', status='completed', outcome='ok', result={'status': 'completed', 'exit_code': 0}, finished='2026-12-15 21:10:00')

        s.units.start(f'wf_enter:{paused_rid}', workflow_id='wf-paused-edd', run_id=paused_rid, corpus='demo', kind='wf_enter', started='2026-12-15 22:00:00')
        s.units.start(f'wf_exit:{paused_rid}', workflow_id='wf-paused-edd', run_id=paused_rid, corpus='demo', kind='wf_exit', started='2026-12-16 01:35:00')
        s.units.finish(f'wf_exit:{paused_rid}', status='completed', outcome='paused', result={'status': 'paused', 'exit_code': 76}, finished='2026-12-16 01:35:00')

    monkeypatch.setattr(monitor, '_list_running_workflows', lambda _r, _a: ([], None))
    monkeypatch.setattr(
        monitor,
        '_describe_workflow',
        lambda _r, _a, wid, rid=None: {
            'workflowExecutionInfo': {
                'status': 'WORKFLOW_EXECUTION_STATUS_COMPLETED',
                'startTime': '2026-12-15T22:00:00+08:00',
            }
        },
    )
    monkeypatch.setattr(
        monitor.daemon,
        'inspect_daemons',
        lambda **_kw: {'temporal': [{}], 'worker': [{}], 'monitor': [{}], 'mcp': [{}], 'run_wait': [], 'warnings': []},
    )

    sweep1 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=False, now_ts=now_ts)
    assert sweep1['upserted'] == []

    # Now a latest workflow completes with exit_code=0 while todo.open == 1 -> MUST alert open_todo.
    with store.Store(db_path) as s:
        s.units.start(f'wf_enter:{done_rid}', workflow_id='wf-done-edd', run_id=done_rid, corpus='demo', kind='wf_enter', started='2026-12-16 01:36:00')
        s.units.start(f'wf_exit:{done_rid}', workflow_id='wf-done-edd', run_id=done_rid, corpus='demo', kind='wf_exit', started='2026-12-16 01:37:00')
        s.units.finish(f'wf_exit:{done_rid}', status='completed', outcome='ok', result={'status': 'completed', 'exit_code': 0}, finished='2026-12-16 01:37:00')

    sweep2 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=False, now_ts=now_ts + 120)
    assert [a['kind'] for a in sweep2['upserted']] == ['workflow_abnormal_exit']
    with store.Store(db_path) as s:
        active = s.alerts.list(status='active')
    assert len(active) == 1 and active[0]['dedupe_key'] == f'wf_exit:{done_rid}:open_todo'


def test_monitor_emits_advisory_agent_long_no_artifact_and_auto_resolves(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    now_ts = datetime(2026, 12, 16, 3, 40, 0).timestamp()
    run_id = 'dddddddd-dddd-dddd-dddd-dddddddddddd'
    wf_id = 'EDD↳提取-demo-转换失败-x-第1轮-030000'

    with store.Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(tmp_path))
        s.units.start(
            'u_fast', workflow_id=wf_id, run_id=run_id, corpus='demo',
            kind='et_agent', started='2026-12-16 03:35:00',
        )
        s.events.emit(
            'unit.heartbeat', run_id=run_id, workflow_id=wf_id, unit_key='u_fast',
            data={'state': 'running_tool', 'elapsed_s': 300.0, 'tool_calls': 12},
            ts='2026-12-16 03:39:50',
        )
        s.units.start(
            'u_long', workflow_id=wf_id, run_id=run_id, corpus='demo',
            kind='et_agent', started='2026-12-16 03:15:00',
        )
        s.events.emit(
            'unit.heartbeat', run_id=run_id, workflow_id=wf_id, unit_key='u_long',
            data={'state': 'running_tool', 'elapsed_s': 1350.0, 'tool_calls': 85},
            ts='2026-12-16 03:39:55',
        )

    monkeypatch.setattr(monitor, '_list_running_workflows', lambda _r, _a: ([], None))
    monkeypatch.setattr(
        monitor.daemon,
        'inspect_daemons',
        lambda **_kw: {'temporal': [{}], 'worker': [{}], 'monitor': [{}], 'mcp': [{}], 'run_wait': [], 'warnings': []},
    )
    dirty_state = {'tests': False}
    monkeypatch.setattr(
        monitor,
        '_has_uncommitted_changes',
        lambda _root, subdir: dirty_state.get(subdir, False),
    )

    sweep1 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=False, now_ts=now_ts)
    assert len(sweep1['upserted']) == 1
    alert = sweep1['upserted'][0]
    assert alert['kind'] == 'agent_long_no_artifact'
    assert alert['severity'] == 'warning'
    assert 'u_long' in alert['summary']
    with store.Store(db_path) as s:
        row = s.alerts.get(alert['id'])
        assert row['evidence']['advisory_only'] is True
        assert row['evidence']['target_dir'] == 'tests'
        assert row['evidence']['tool_calls'] == 85

    # Agent writes a candidate test file under tests/ -> alert auto-resolves without manual ack/kill.
    dirty_state['tests'] = True
    sweep2 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=False, now_ts=now_ts + 30)
    assert sweep2['auto_resolved'] >= 1
    with store.Store(db_path) as s:
        assert s.alerts.list(status='active') == []
        assert s.alerts.get(alert['id'])['status'] == 'resolved'


def test_monitor_emits_critical_tree_monotonic_violation_and_auto_resolves(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    now_ts = datetime(2026, 12, 16, 22, 30, 0).timestamp()
    wf_id = 'EDD主流程-demo-1216_220000'
    run_id = 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee'

    with store.Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(tmp_path))
        for uk, stg, kind, ts in (
            ('edd:stem_bench:demo', 'runtime', 'u_stem_bench_classify', '2026-12-16 22:00:01'),
            # Stage regression after runtime triggers monotonic tree violation.
            ('edd:stem_build:demo', 'build', 'u_stem_build', '2026-12-16 22:00:05'),
        ):
            s.units.start(
                uk, workflow_id=wf_id, run_id=run_id, corpus='demo',
                stage=stg, kind=kind, started=ts,
            )
            s.units.finish(uk, status='completed', outcome='ok', finished=ts)

    monkeypatch.setattr(monitor, '_list_running_workflows', lambda _r, _a: ([], None))
    monkeypatch.setattr(
        monitor.daemon,
        'inspect_daemons',
        lambda **_kw: {'temporal': [{}], 'worker': [{}], 'monitor': [{}], 'mcp': [{}], 'run_wait': [], 'warnings': []},
    )

    sweep1 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=True, now_ts=now_ts)
    mono_alerts = [a for a in sweep1['upserted'] if a['kind'] == 'tree_monotonic_violation']
    assert len(mono_alerts) == 1
    assert mono_alerts[0]['severity'] == 'critical'
    assert '1 inversions' in mono_alerts[0]['summary']

    # Fixing the DB state (clean monotonic sequence) auto-resolves the alert on next productivity sweep.
    with store.Store(db_path) as s, s.tx():
        s.conn.execute("UPDATE units SET stage = 'runtime' WHERE unit_key = 'edd:stem_build:demo'")

    sweep2 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=True, now_ts=now_ts + 300)
    assert sweep2['auto_resolved'] >= 1
    with store.Store(db_path) as s:
        assert s.alerts.list(status='active') == []
        assert s.alerts.get(mono_alerts[0]['id'])['status'] == 'resolved'


def test_monitor_does_not_reopen_resolved_workflow_abnormal_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    now_ts = datetime(2026, 12, 17, 11, 20, 0).timestamp()
    wf_id = 'EDD主流程-demo-1217_111500'
    run_id = 'ffffffff-ffff-ffff-ffff-ffffffffffff'

    with store.Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(tmp_path))
        s.units.start(
            f'wf_enter:{run_id}', workflow_id=wf_id, run_id=run_id,
            corpus='demo', kind='wf_enter', started='2026-12-17 11:15:00',
        )

    monkeypatch.setattr(monitor, '_list_running_workflows', lambda _r, _a: ([], None))
    monkeypatch.setattr(
        monitor, '_describe_workflow',
        lambda _r, _a, wid, rid: {'workflowExecutionInfo': {'status': 'WORKFLOW_EXECUTION_STATUS_COMPLETED', 'startTime': '2026-12-17T03:15:00Z'}},
    )
    monkeypatch.setattr(
        monitor.daemon,
        'inspect_daemons',
        lambda **_kw: {'temporal': [{}], 'worker': [{}], 'monitor': [{}], 'mcp': [{}], 'run_wait': [], 'warnings': []},
    )

    sweep1 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=False, now_ts=now_ts)
    assert len(sweep1['upserted']) == 1
    aid = sweep1['upserted'][0]['id']
    assert sweep1['upserted'][0]['kind'] == 'workflow_abnormal_exit'

    with store.Store(db_path) as s:
        s.alerts.resolve(aid, resolution='handled by supervisor', ts='2026-12-17 11:20:05')

    sweep2 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=False, now_ts=now_ts + 30)
    assert sweep2['upserted'] == []
    with store.Store(db_path) as s:
        assert s.alerts.list(status='active') == []
        assert s.alerts.get(aid)['status'] == 'resolved'


def test_monitor_dedupes_tree_monotonic_by_prev_unit_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    now_ts = datetime(2026, 12, 24, 15, 0, 0).timestamp()
    with store.Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(tmp_path))

    current = [{
        'prev_unit_key': 'control:abort:hist',
        'curr_unit_key': 'bisect:batch_build:hist:9',
        'prev_ts': '2026-12-21 14:40:16',
        'curr_ts': '2026-12-21 04:44:38',
    }]

    from util import check_tree_monotonic

    monkeypatch.setattr(check_tree_monotonic, 'check_db', lambda _p: list(current))
    monkeypatch.setattr(monitor, '_list_running_workflows', lambda _r, _a: ([], None))
    monkeypatch.setattr(
        monitor.daemon,
        'inspect_daemons',
        lambda **_kw: {'temporal': [{}], 'worker': [{}], 'monitor': [{}], 'mcp': [{}], 'run_wait': [], 'warnings': []},
    )

    sweep1 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=True, now_ts=now_ts)
    mono1 = [a for a in sweep1['upserted'] if a['kind'] == 'tree_monotonic_violation']
    assert len(mono1) == 1
    aid = mono1[0]['id']

    with store.Store(db_path) as s:
        s.alerts.ack(aid, note='historical inversion', ts='2026-12-24 15:00:10')

    # Sliding neighbor shifts curr_unit_key while prev_unit_key stays identical.
    current[0] = {
        'prev_unit_key': 'control:abort:hist',
        'curr_unit_key': 'bisect:batch_build:hist:10',
        'prev_ts': '2026-12-21 14:40:16',
        'curr_ts': '2026-12-21 04:44:54',
    }
    sweep2 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=True, now_ts=now_ts + 300)
    mono2 = [a for a in sweep2['upserted'] if a['kind'] == 'tree_monotonic_violation']
    assert len(mono2) == 1
    assert mono2[0]['id'] == aid
    assert mono2[0]['status'] == 'acked'
    assert mono2[0]['is_new'] is False
    with store.Store(db_path) as s:
        assert s.alerts.list(status='open') == []

    # A new inversion source (different prev_unit_key) still opens a new alert.
    current[0] = {
        'prev_unit_key': 'control:abort:other',
        'curr_unit_key': 'bisect:batch_build:other:1',
        'prev_ts': '2026-12-24 15:00:00',
        'curr_ts': '2026-12-24 14:00:00',
    }
    sweep3 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=True, now_ts=now_ts + 600)
    mono3 = [a for a in sweep3['upserted'] if a['kind'] == 'tree_monotonic_violation']
    assert len(mono3) == 1
    assert mono3[0]['id'] != aid
    assert mono3[0]['status'] == 'open'
    assert mono3[0]['is_new'] is True

    # Resolving a historical inversion keeps it resolved on later sweeps while
    # still surfacing any new unresolved inversion.
    with store.Store(db_path) as s:
        s.alerts.resolve(mono3[0]['id'], resolution='historical overlap resolved', ts='2026-12-24 15:11:00')
    sweep4 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=True, now_ts=now_ts + 900)
    assert [a for a in sweep4['upserted'] if a['kind'] == 'tree_monotonic_violation'] == []

    current.append({
        'prev_unit_key': 'wf:exit:brand_new',
        'curr_unit_key': 'wf:enter:brand_new_2',
        'prev_ts': '2026-12-24 15:20:00',
        'curr_ts': '2026-12-24 15:19:00',
    })
    sweep5 = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=True, now_ts=now_ts + 1200)
    mono5 = [a for a in sweep5['upserted'] if a['kind'] == 'tree_monotonic_violation']
    assert len(mono5) == 1
    assert mono5[0]['is_new'] is True
    assert mono5[0]['status'] == 'open'


def test_monitor_heartbeat_and_tool_calls_scoped_to_current_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reusing a unit_key in a fresh run must never inherit stale heartbeats
    or tool_call counts from a prior run_id."""
    db_path = tmp_path / '.alforce' / 'state.db'
    now_ts = datetime(2026, 12, 28, 9, 52, 20).timestamp()
    ukey = 'tdd:fix:test_gap_demo:2'

    with store.Store(db_path) as s:
        # Prior run hours earlier left a heartbeat + 100 tool calls under same unit_key.
        s.events.emit(
            'unit.heartbeat',
            run_id='old-run-id',
            workflow_id='wf-old',
            unit_key=ukey,
            data={'state': 'running_tool', 'elapsed_s': 360.0, 'tool_calls': 100},
            ts='2026-12-28 06:01:43',
        )
        for idx in range(90):
            s.events.emit(
                'agent.tool_call',
                run_id='old-run-id',
                workflow_id='wf-old',
                unit_key=ukey,
                data={'tool_name': 'run_command', 'idx': idx},
                ts='2026-12-28 06:01:40',
            )
        # Fresh run just started 1 second ago and has not emitted its first heartbeat yet.
        s.units.start(
            ukey,
            workflow_id='wf-new',
            run_id='new-run-id',
            corpus='',
            kind='tdd_agent_fix',
            started='2026-12-28 09:52:19',
        )

    monkeypatch.setattr(monitor, '_list_running_workflows', lambda _r, _a: ([], None))
    monkeypatch.setattr(monitor, '_describe_workflow', lambda _r, _a, _w, _rid=None: None)
    monkeypatch.setattr(monitor, '_has_uncommitted_changes', lambda _r, _d: False)
    monkeypatch.setattr(
        monitor.daemon,
        'inspect_daemons',
        lambda **_kw: {'temporal': [{}], 'worker': [{}], 'monitor': [{}], 'mcp': [{}], 'run_wait': [], 'warnings': []},
    )

    sweep = monitor.inspect_once(tmp_path, db_path=db_path, check_productivity=False, now_ts=now_ts)
    kinds = {a['kind'] for a in sweep['upserted']}
    assert 'heartbeat_stale' not in kinds
    assert 'agent_long_no_artifact' not in kinds
