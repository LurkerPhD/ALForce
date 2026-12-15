"""Tests for P2b: event persistence, watch/status TUI, webprogress derivation, and log rotation."""

from __future__ import annotations

import io
import pytest
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'util'))

import alforce_cli  # noqa: E402
from agent_runner import HeartbeatInfo  # noqa: E402
from edd import agent as edd_agent  # noqa: E402
from edd import events, runner, state as st, store, todo_v2, watch, webprogress  # noqa: E402
from flow import run as flow_run  # noqa: E402
from stream_parsers import StreamEvent  # noqa: E402


def _make_store(tmp_path: Path) -> store.Store:
    return store.Store(tmp_path / 'state.db')


def _populate_store(s: store.Store) -> events.EventSink:
    sink = events.EventSink(
        store=s,
        run_id='run-42',
        workflow_id='edd-demo',
        unit_key='u_tdd_fix:e1:1',
    )
    s.stems.replace_all(
        'build_demo',
        {
            'src/a.f90': st.STATE_PASS,
            'src/b.f90': st.STATE_WIP,
            'src/c.f90': st.STATE_DIFF,
            'src/d.f90': st.STATE_TODO,
        },
        target_dir='/tmp/lane-e/build_demo',
    )
    s.todo.upsert(todo_v2.Entry(
        id='gap_demo_1',
        status=todo_v2.TodoStatus.OPEN,
        kind='gap',
        stem='src/c.f90',
        test='gap_demo_1',
        fail_type=todo_v2.FailType.DIFF,
        configs=['i4_gfortran'],
        log_path='',
        created='2026-12-12 10:00:00',
        retries=1,
        body='demo failure',
    ))
    s.todo.upsert(todo_v2.Entry(
        id='gap_demo_0',
        status=todo_v2.TodoStatus.DONE,
        kind='gap',
        stem='src/a.f90',
        test='gap_demo_0',
        fail_type=todo_v2.FailType.BUILD_FAIL,
        configs=['i4_gfortran'],
        log_path='',
        created='2026-12-12 09:00:00',
        retries=0,
        body='fixed',
    ))
    s.units.start(
        'u_prepare:build_demo',
        workflow_id='edd-demo',
        run_id='run-42',
        kind='prepare',
        attempt=1,
        started='2026-12-12 10:00:00',
    )
    s.units.finish(
        'u_prepare:build_demo',
        status='completed',
        git_commit='abcdef1234567890',
        finished='2026-12-12 10:01:00',
    )
    s.units.start(
        'u_tdd_fix:e1:1',
        workflow_id='edd-demo',
        run_id='run-42',
        kind='tdd_fix',
        attempt=1,
        started='2026-12-12 10:02:00',
    )
    events.emit_unit_start(sink, 'u_tdd_fix:e1:1', kind='tdd_fix', attempt=1)
    on_ev = events.make_agent_event_cb(sink)
    on_ev(StreamEvent(
        kind='tool_call',
        backend='claude',
        tool_name='Read',
        tool_call_id='tc_1',
        tool_input={'file_path': 'src/alforce/lowering.py'},
    ))
    on_ev(StreamEvent(
        kind='tool_result',
        backend='claude',
        tool_name='Read',
        tool_call_id='tc_1',
        tool_output='file contents',
    ))
    on_ev(StreamEvent(
        kind='tool_call',
        backend='claude',
        tool_name='Bash',
        tool_call_id='tc_2',
        tool_input={'command': 'python3 scripts_v2/test.py run gap_demo_1'},
    ))
    on_hb = events.make_heartbeat_cb(sink)
    on_hb(HeartbeatInfo(
        elapsed_s=45.2,
        last_tool_call='Bash',
        output_lines=128,
        output_bytes=8192,
    ))
    on_bp = events.make_build_progress_cb(sink, label='gfortran i4')
    on_bp(7, 10, '[7/10] Building CXX object foo.cpp.o')
    events.emit_test_result(
        sink,
        runner.RunResult('gap_demo_1', 'gfortran', False, runner.PASS, elapsed=1.25),
    )
    events.emit_bench_case(
        sink,
        'case_01',
        'PASS',
        elapsed_s=3.4,
        corpus='build_demo',
        stem='src/b.f90',
    )
    events.emit_stop_requested(sink, reason='operator requested stop', target='build_demo')
    return sink


class TestEventPersistence:
    def test_agent_event_and_heartbeat_callbacks_persist_to_store(self, tmp_path: Path):
        with _make_store(tmp_path) as s:
            sink = events.EventSink(
                store=s,
                run_id='r1',
                workflow_id='wf1',
                unit_key='u1',
            )
            on_ev = events.make_agent_event_cb(sink)
            on_ev(StreamEvent(
                kind='tool_call', backend='claude', tool_name='Edit',
                tool_call_id='call_1', tool_input={'path': 'a.py'},
            ))
            on_ev(StreamEvent(
                kind='tool_result', backend='claude', tool_name='Edit',
                tool_call_id='call_1', tool_output='ok', is_error=False,
            ))
            on_ev(StreamEvent(kind='text', backend='claude', text='Done editing'))
            on_ev(StreamEvent(kind='usage', backend='claude', usage={'input_tokens': 100}))
            on_ev(StreamEvent(kind='final', backend='claude', status='success', text='All good'))
            on_ev(StreamEvent(kind='raw', backend='claude', raw_line='ignored by default'))

            on_hb = events.make_heartbeat_cb(sink)
            on_hb(HeartbeatInfo(elapsed_s=15.0, last_tool_call='Edit', output_lines=5, output_bytes=200))

            rows = s.events.query(run_id='r1')
            kinds = [r['kind'] for r in rows]
            assert kinds == [
                'agent.tool_call',
                'agent.tool_result',
                'agent.text',
                'agent.usage',
                'agent.final',
                'unit.heartbeat',
            ]
            assert rows[0]['data']['tool_name'] == 'Edit'
            assert rows[0]['span'] == 'agent'
            assert rows[5]['data']['last_tool_call'] == 'Edit'
            assert rows[5]['data']['output_lines'] == 5

            # include_raw=True emits agent.raw as well
            on_ev_raw = events.make_agent_event_cb(sink, include_raw=True)
            on_ev_raw(StreamEvent(kind='raw', backend='claude', raw_line='raw line'))
            raw_rows = s.events.query(kind='agent.raw')
            assert len(raw_rows) == 1
            assert raw_rows[0]['data']['text'] == 'raw line'

    def test_ninja_progress_callback_streams_into_store_events(self, tmp_path: Path):
        with _make_store(tmp_path) as s:
            sink = events.EventSink(store=s, run_id='r-build', unit_key='u_build')
            on_prog = events.make_build_progress_cb(sink, label='gfortran i4')
            cmd = [
                sys.executable, '-c',
                'print("[1/3] Compiling a.cpp"); '
                'print("[2/3] Compiling b.cpp"); '
                'print("plain note"); '
                'print("[3/3] Linking app")',
            ]
            cp = flow_run._run_ninja(cmd, on_progress=on_prog)
            assert cp.returncode == 0

            rows = s.events.query(run_id='r-build', kind='build.progress')
            assert [(r['data']['current'], r['data']['total']) for r in rows] == [
                (1, 3), (2, 3), (3, 3),
            ]
            assert rows[-1]['data']['label'] == 'gfortran i4'
            assert 'Linking app' in rows[-1]['data']['line']

    def test_test_bench_unit_and_stop_helpers(self, tmp_path: Path):
        with _make_store(tmp_path) as s:
            sink = events.EventSink(store=s, run_id='r2', workflow_id='wf2')
            events.emit_unit_start(sink, 'u_test:1', kind='verify', attempt=2)
            events.emit_test_result(
                sink,
                runner.RunResult('t_alpha', 'ifort', True, runner.DIFF, elapsed=2.5, detail='mismatch'),
            )
            events.emit_bench_case(
                sink, 'b_01', 'TIMEOUT', elapsed_s=60.0, corpus='build_x', stem='s.f90',
            )
            events.emit_stop_requested(sink, reason='user stop', target='build_x')
            events.emit_unit_finish(sink, 'u_test:1', status='completed', git_commit='1234abcd')

            rows = s.events.query(run_id='r2')
            assert [r['kind'] for r in rows] == [
                'unit.start',
                'test.result',
                'bench.case',
                'stop.requested',
                'unit.finish',
            ]
            assert rows[1]['data']['config'] == 'i8_ifort'
            assert rows[1]['data']['status'] == 'DIFF'
            assert rows[2]['data']['case_id'] == 'b_01'
            assert rows[4]['data']['git_commit'] == '1234abcd'

    def test_edd_agent_run_wires_active_sink_without_breaking_default_callers(
        self, tmp_path: Path, monkeypatch,
    ):
        seen_kwargs: list[dict] = []

        def fake_run_agent(_prompt, **kwargs):
            seen_kwargs.append(kwargs)
            if 'on_event' in kwargs:
                kwargs['on_event'](StreamEvent(
                    kind='tool_call', backend='claude', tool_name='Grep',
                    tool_call_id='g1', tool_input={'pattern': 'foo'},
                ))
            if 'on_heartbeat' in kwargs:
                kwargs['on_heartbeat'](HeartbeatInfo(
                    elapsed_s=15.5, last_tool_call='Grep', output_lines=3, output_bytes=99,
                ))
            return 0

        monkeypatch.setattr(edd_agent, 'run_agent', fake_run_agent)

        # Without an active sink, on_event / on_heartbeat are not injected.
        assert edd_agent.run('p', 'lbl', tmp_path) == 0
        assert 'on_event' not in seen_kwargs[-1]
        assert 'on_heartbeat' not in seen_kwargs[-1]

        # With an active sink, callbacks are injected and composed with caller callbacks.
        caller_seen: list[str] = []
        with _make_store(tmp_path) as s:
            sink = events.EventSink(store=s, run_id='r-agent', unit_key='u_agent')
            with events.use_sink(sink):
                rc = edd_agent.run(
                    'p', 'lbl', tmp_path,
                    on_event=lambda ev: caller_seen.append(ev.tool_name),
                )
            assert rc == 0
            assert caller_seen == ['Grep']
            ev_rows = s.events.query(run_id='r-agent')
            assert [r['kind'] for r in ev_rows] == ['agent.tool_call', 'unit.heartbeat']


class TestStatusAndWatch:
    def test_status_text_and_json_cli(self, tmp_path: Path, capsys):
        db_path = tmp_path / 'state.db'
        with store.Store(db_path) as s:
            _populate_store(s)

        rc_text = alforce_cli.main(['status', '--db', str(db_path), '--corpus', 'build_demo'])
        assert rc_text == 0
        out_text = capsys.readouterr().out
        assert 'STOP REQUESTED' in out_text
        assert 'u_tdd_fix:e1:1' in out_text
        assert '[7/10]' in out_text
        assert 'Bash' in out_text
        assert 'demo' in out_text
        assert 'gap_demo_1' in out_text

        rc_json = alforce_cli.main([
            'status', '--db', str(db_path), '--corpus', 'build_demo', '--json',
        ])
        assert rc_json == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload['db_exists'] is True
        assert len(payload['active_units']) == 1
        assert payload['active_units'][0]['unit_key'] == 'u_tdd_fix:e1:1'
        assert payload['stop_requested']['reason'] == 'operator requested stop'
        assert payload['latest_heartbeat']['last_tool_call'] == 'Bash'
        assert payload['build_progress']['current'] == 7
        assert payload['build_progress']['total'] == 10
        assert [t['tool_name'] for t in payload['recent_tool_calls']] == ['Read', 'Bash']
        assert payload['test_progress']['counts']['PASS'] == 1
        assert payload['bench_progress']['counts']['PASS'] == 1
        assert payload['corpora']['demo']['total'] == 4
        assert payload['todo']['open'] == 1
        assert payload['todo']['done'] == 1

    def test_watch_once_renders_dashboard_within_latency_budget(self, tmp_path: Path):
        db_path = tmp_path / 'state.db'
        with store.Store(db_path) as s:
            _populate_store(s)

        buf = io.StringIO()
        console = Console(file=buf, width=120, force_terminal=False)
        t0 = time.monotonic()
        rc = watch.run_watch(db_path, corpus='build_demo', interval=1.0, once=True, console=console)
        elapsed = time.monotonic() - t0

        assert rc == 0
        assert elapsed < 2.0, f'watch --once exceeded 2s latency budget: {elapsed:.3f}s'
        rendered = buf.getvalue()
        assert 'ALForce Watch' in rendered
        assert 'STOP REQUESTED' in rendered
        assert 'u_tdd_fix:e1:1' in rendered
        assert '[7/10]' in rendered
        assert 'Bash' in rendered
        assert 'demo' in rendered

    def test_cli_watch_once_and_missing_db(self, tmp_path: Path, capsys):
        missing = tmp_path / 'does_not_exist.db'
        rc_st = alforce_cli.main(['status', '--db', str(missing), '--json'])
        assert rc_st == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload['db_exists'] is False
        assert payload['active_units'] == []

        rc_wt = alforce_cli.main(['watch', '--db', str(missing), '--once'])
        assert rc_wt == 0
        assert 'not found' in capsys.readouterr().out


class TestWebprogressStoreDerivation:
    def test_derive_and_export_from_store(self, tmp_path: Path):
        with _make_store(tmp_path) as s:
            sink = _populate_store(s)
            sink.emit(
                'webprogress.batch',
                {
                    'corpus': 'build_demo',
                    'stems': ['src/a.f90'],
                    'outcome': 'clean',
                    'layer': 0,
                    'level': 0,
                    'parent': None,
                },
                span='webprogress',
            )
            sink.emit(
                'stem.landed',
                {
                    'corpus': 'build_demo',
                    'stem': 'src/c.f90',
                    'status': 'DIFF',
                    'layer': 1,
                },
                span='edd',
            )

            out_dir = tmp_path / 'web_out'
            paths = webprogress.export_from_store(s, 'build_demo', out_dir)
            ckpt = json.loads(paths['ckpt'].read_text(encoding='utf-8'))
            assert ckpt['clean'] == ['src/a.f90']
            assert ckpt['bad'] == ['src/c.f90']
            assert ckpt['suspect'] == ['src/b.f90', 'src/d.f90']
            assert len(ckpt['active_units']) == 1
            assert ckpt['latest_heartbeat']['last_tool_call'] == 'Bash'
            assert ckpt['latest_build']['current'] == 7
            assert [t['tool_name'] for t in ckpt['recent_tools']] == ['Read', 'Bash']

            ev_lines = [
                json.loads(ln)
                for ln in paths['events'].read_text(encoding='utf-8').splitlines()
                if ln.strip()
            ]
            assert ev_lines[0]['type'] == 'init'
            assert ev_lines[0]['total'] == 4
            assert ev_lines[0]['clean'] == ['src/a.f90']
            assert ev_lines[0]['bad'] == ['src/c.f90']
            batches = [e for e in ev_lines if e['type'] == 'batch']
            assert len(batches) == 2
            assert [b['seq'] for b in batches] == [1, 2]
            assert batches[0]['stems'] == ['src/a.f90']
            assert batches[0]['outcome'] == 'clean'
            assert batches[1]['stems'] == ['src/c.f90']
            assert batches[1]['outcome'] == 'bad'

    def test_emit_event_mirrors_batch_to_active_sink(self, tmp_path: Path):
        target = tmp_path / 'build_mirror'
        target.mkdir()
        ctx = SimpleNamespace(
            target_dir=target,
            state_path=target / 'f2c_state.json',
            webprogress_seq=0,
        )
        with _make_store(tmp_path) as s:
            sink = events.EventSink(store=s, run_id='r-web')
            with events.use_sink(sink):
                webprogress.emit_event(
                    ctx,
                    webprogress.batch_event(ctx, ['src/x.f90'], 'clean', layer=0),
                )
            rows = s.events.query(run_id='r-web', kind='webprogress.batch')
            assert len(rows) == 1
            assert rows[0]['data']['stems'] == ['src/x.f90']
            assert rows[0]['data']['outcome'] == 'clean'


class TestLogRotation:
    def test_rotate_log_preserves_previous_runs_without_truncation(self, tmp_path: Path):
        log_file = tmp_path / 'edd_loop.log'
        # Missing file -> no-op
        assert events.rotate_log(log_file, ts='20261212_100000') is None

        # Empty file -> no-op
        log_file.write_text('', encoding='utf-8')
        assert events.rotate_log(log_file, ts='20261212_100000') is None

        # Non-empty file -> archived to <stem>.<ts>.log
        log_file.write_text('run 1 output\n', encoding='utf-8')
        archived1 = events.rotate_log(log_file, ts='20261212_100000')
        assert archived1 == tmp_path / 'edd_loop.20261212_100000.log'
        assert archived1.read_text(encoding='utf-8') == 'run 1 output\n'
        assert not log_file.exists()

        # Second run with same timestamp disambiguates with .1
        log_file.write_text('run 2 output\n', encoding='utf-8')
        archived2 = events.rotate_log(log_file, ts='20261212_100000')
        assert archived2 == tmp_path / 'edd_loop.20261212_100000.1.log'
        assert archived2.read_text(encoding='utf-8') == 'run 2 output\n'

    def test_edd_agent_run_rotates_existing_log_before_invoking_runner(
        self, tmp_path: Path, monkeypatch,
    ):
        log_file = tmp_path / 'agent.log'
        log_file.write_text('previous agent run\n', encoding='utf-8')

        def fake_run_agent(_prompt, *, log_path=None, **_kwargs):
            # Previous log must already be moved aside before run_agent opens it.
            assert log_path is not None
            assert not Path(log_path).exists()
            Path(log_path).write_text('new agent run\n', encoding='utf-8')
            return 0

        monkeypatch.setattr(edd_agent, 'run_agent', fake_run_agent)
        rc = edd_agent.run('prompt', 'test-agent', tmp_path, log_path=log_file)
        assert rc == 0
        assert log_file.read_text(encoding='utf-8') == 'new agent run\n'
        rotated = sorted(tmp_path.glob('agent.*.log'))
        assert len(rotated) == 1
        assert rotated[0].read_text(encoding='utf-8') == 'previous agent run\n'


class TestWatchTreeScrollingAndBilingual:
    def test_collect_snapshot_paginates_full_history(self, tmp_path: Path):
        db_path = tmp_path / 'state.db'
        with store.Store(db_path) as s:
            for i in range(1, 16):
                uk = f'u_step_{i:02d}'
                s.units.start(
                    uk,
                    workflow_id='EDD主流程-demo-续跑-1214_154500',
                    kind='tdd_fix',
                    attempt=1,
                    started=f'2026-12-14 15:00:{i:02d}',
                )
                s.units.finish(uk, status='completed', finished=f'2026-12-14 15:01:{i:02d}')
                s.events.emit(
                    'agent.tool_call',
                    {'backend': 'codex', 'tool_name': f'Tool_{i:02d}', 'tool_input': {'path': f'f{i}'}},
                    unit_key=uk,
                    ts=f'2026-12-14 15:00:{i:02d}',
                )

        page0 = watch.collect_snapshot(db_path, recent_units=5, recent_tools=5, unit_offset=0, tool_offset=0)
        assert page0['units_total'] == 15
        assert page0['tool_calls_total'] == 15
        assert len(page0['recent_units']) == 5
        assert len(page0['recent_tool_calls']) == 5

        page2 = watch.collect_snapshot(db_path, recent_units=5, recent_tools=5, unit_offset=10, tool_offset=10)
        assert len(page2['recent_units']) == 5
        assert page2['recent_units'][0]['unit_key'] == 'u_step_05'
        assert page2['recent_tool_calls'][0]['tool_name'] == 'Tool_01'

    def test_workflow_tree_hierarchy_and_live_language_toggle(self, tmp_path: Path):
        db_path = tmp_path / 'state.db'
        with store.Store(db_path) as s:
            s.units.start(
                'edd:convert:demo',
                workflow_id='EDD主流程-demo-续跑-1214_154500',
                corpus='demo',
                stage='convert',
                kind='convert',
                started='2026-12-14 15:45:01',
            )
            s.units.finish('edd:convert:demo', status='completed', finished='2026-12-14 15:45:10')
            s.units.start(
                'fix:et_agent:demo:a.f90:1:1',
                workflow_id='EDD↳提取-demo-转换失败-a-第1轮-154500',
                parent_workflow_id='EDD主流程-demo-续跑-1214_154500',
                corpus='demo',
                stage='convert',
                kind='et_agent',
                started='2026-12-14 15:45:11',
            )
            s.units.start(
                'tdd:fix:gap_a:1',
                workflow_id='EDD↳提取↳TDD-demo-gap_a-第1轮-154500',
                parent_workflow_id='EDD↳提取-demo-转换失败-a-第1轮-154500',
                corpus='demo',
                stage='convert',
                kind='tdd_fix',
                started='2026-12-14 15:45:12',
            )
            s.units.start(
                'tdd:fix:global_item:1',
                workflow_id='TDD主流程-清空待修队列-1214_155350',
                kind='tdd_fix',
                started='2026-12-14 15:53:50',
            )

        snap = watch.collect_snapshot(db_path, recent_units=20)
        st = watch.WatchState(lang='zh', unit_limit=20, tool_limit=10)

        buf_zh = io.StringIO()
        Console(file=buf_zh, width=140, force_terminal=False).print(watch.build_dashboard(snap, state=st))
        out_zh = buf_zh.getvalue()
        assert '工作流执行树' in out_zh
        assert 'demo' in out_zh
        assert '① 转译阶段' in out_zh
        assert '全局' in out_zh
        assert '全局待修队列' not in out_zh
        assert 'EDD主流程-demo-续跑-1214_154500' in out_zh
        assert 'EDD↳提取-demo-转换失败-a-第1轮-154500' in out_zh
        assert 'EDD↳提取↳TDD-demo-gap_a-第1轮-154500' in out_zh
        assert 'TDD主流程-清空待修队列-1214_155350' in out_zh
        assert '运行中' in out_zh
        assert '已完成' in out_zh
        assert 'l:English' in out_zh
        for leaked_en in ('Workflow Tree', 'Live Progress', 'Heartbeat:', 'Scope', 'Breakdown', 'Focus:'):
            assert leaked_en not in out_zh, leaked_en

        # Toggle language live with 'l' -> only 'l:中文' toggle hint may contain CJK
        assert watch.apply_watch_key(st, 'l', units_total=4, tools_total=0) is False
        assert st.lang == 'en'
        buf_en = io.StringIO()
        Console(file=buf_en, width=140, force_terminal=False).print(watch.build_dashboard(snap, state=st))
        out_en = buf_en.getvalue()
        assert 'l:中文' in out_en
        import re
        out_en_body = out_en.replace('l:中文', '')
        assert not re.search(r'[\u4e00-\u9fff]', out_en_body), f'CJK leaked in English mode: {out_en}'
        assert 'Workflow Tree' in out_en
        assert 'demo' in out_en
        assert '1. F2C Convert' in out_en
        assert 'Global' in out_en
        assert 'Global TDD Queue' not in out_en
        assert 'EDD-demo-resume-1214_154500' in out_en
        assert 'EDD-Fix-demo-convert-a-try1-154500' in out_en
        assert 'EDD-Fix-TDD-demo-gap_a-try1-154500' in out_en
        assert 'TDD-drain-queue-1214_155350' in out_en

    def test_apply_watch_key_scrolling_and_quit(self):
        st = watch.WatchState(lang='zh', focus='page', page_total_lines=50, viewport_height=10, unit_limit=5, tool_limit=5)
        # Whole-page scrolling first
        assert watch.apply_watch_key(st, 'j', units_total=20, tools_total=12) is False
        assert st.page_offset == 1
        watch.apply_watch_key(st, 'd', units_total=20, tools_total=12)
        assert st.page_offset == 6
        watch.apply_watch_key(st, 'G', units_total=20, tools_total=12)
        assert st.page_offset == 40
        watch.apply_watch_key(st, 'g', units_total=20, tools_total=12)
        assert st.page_offset == 0

        # Tab cycles page -> units -> tools -> page
        watch.apply_watch_key(st, '\t', units_total=20, tools_total=12)
        assert st.focus == 'units'
        watch.apply_watch_key(st, 'j', units_total=20, tools_total=12)
        assert st.unit_cursor == 1
        assert st.unit_offset == 0
        for _ in range(5):
            watch.apply_watch_key(st, 'j', units_total=20, tools_total=12)
        assert st.unit_cursor == 6
        assert st.unit_offset == 2
        watch.apply_watch_key(st, '\t', units_total=20, tools_total=12)
        assert st.focus == 'tools'
        watch.apply_watch_key(st, '\x1b[B', units_total=20, tools_total=12)
        assert st.tool_cursor == 1
        for _ in range(4):
            watch.apply_watch_key(st, '\x1b[B', units_total=20, tools_total=12)
        assert st.tool_cursor == 4
        assert st.tool_offset == 1
        watch.apply_watch_key(st, 'i', units_total=20, tools_total=12)
        assert st.show_detail is False
        watch.apply_watch_key(st, 'i', units_total=20, tools_total=12)
        assert st.show_detail is True
        watch.apply_watch_key(st, '0', units_total=20, tools_total=12)
        assert st.focus == 'page'
        assert watch.apply_watch_key(st, 'q', units_total=20, tools_total=12) is True

    def test_watch_real_pty_shortcuts_l_and_q(self, tmp_path: Path):
        import os
        import pty
        import select
        import subprocess

        db_path = tmp_path / 'state.db'
        with store.Store(db_path) as s:
            _populate_store(s)

        master_fd, slave_fd = pty.openpty()
        env = dict(os.environ)
        env['TERM'] = 'xterm-256color'
        proc = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / 'alforce_cli.py'),
                'watch',
                '--db',
                str(db_path),
                '--interval',
                '0.2',
            ],
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            env=env,
            start_new_session=True,
            close_fds=True,
        )
        os.close(slave_fd)

        chunks: list[bytes] = []

        def _drain(wait_s: float) -> bytes:
            end = time.monotonic() + wait_s
            out = bytearray()
            while time.monotonic() < end:
                r, _, _ = select.select([master_fd], [], [], 0.05)
                if not r:
                    if out:
                        break
                    continue
                try:
                    data = os.read(master_fd, 4096)
                except OSError:
                    break
                if not data:
                    break
                out.extend(data)
            chunks.append(bytes(out))
            return bytes(out)

        try:
            # Wait for initial Chinese dashboard frame with pinned footer tab bar
            seen_zh = False
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                chunk = _drain(0.25).decode('utf-8', errors='ignore')
                if '0:整页' in chunk and '整页总览' in chunk:
                    seen_zh = True
                    break
            assert seen_zh, f'initial ZH frame + footer not seen: {b"".join(chunks).decode("utf-8", errors="ignore")[-600:]}'

            # Switch to sub-page 1 (工作流树), then 2 (工具历史), then toggle 'l' to EN
            os.write(master_fd, b'1')
            _drain(0.2)
            os.write(master_fd, b'l')
            seen_en = False
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                chunk = _drain(0.2).decode('utf-8', errors='ignore')
                if 'Workflow Tree' in chunk and '0:Overview' in chunk:
                    seen_en = True
                    break
            assert seen_en, f'live EN frame after pressing 1 + l not seen: {b"".join(chunks).decode("utf-8", errors="ignore")[-600:]}'

            # Press 'q' to quit cleanly
            os.write(master_fd, b'q')
            rc = proc.wait(timeout=5)
            assert rc == 0
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)
            os.close(master_fd)

    def test_workflow_tree_scroll_keeps_corpus_order_stable(self, tmp_path: Path):
        db_path = tmp_path / 'state.db'
        with store.Store(db_path) as s:
            for i in range(4):
                s.units.start(
                    f'edd:step_new_{i}:build_netcdf_fortran',
                    workflow_id='EDD主流程-netcdf_fortran-续跑-1214_160747',
                    corpus='netcdf_fortran',
                    stage='convert',
                    kind='convert',
                    started=f'2026-12-14 16:07:{47 + i:02d}',
                )
                s.units.finish(
                    f'edd:step_new_{i}:build_netcdf_fortran',
                    status='completed',
                    finished=f'2026-12-14 16:07:{47 + i:02d}',
                )
            for i in range(3):
                s.units.start(
                    f'tdd:fix:global_q_{i}:1',
                    workflow_id='TDD主流程-清空待修队列-1214_155350',
                    kind='tdd_fix',
                    started=f'2026-12-14 15:53:{50 + i:02d}',
                )
                s.units.finish(
                    f'tdd:fix:global_q_{i}:1',
                    status='completed',
                    finished=f'2026-12-14 15:53:{50 + i:02d}',
                )
            for i in range(3):
                s.units.start(
                    f'fix:et_agent:build_netcdf_fortran:f_{i}.F:1:1',
                    workflow_id='EDD↳提取-netcdf_fortran-转换失败-f-第1轮-154647',
                    corpus='netcdf_fortran',
                    stage='convert',
                    kind='et_agent',
                    started=f'2026-12-14 15:46:{47 + i:02d}',
                )
                s.units.finish(
                    f'fix:et_agent:build_netcdf_fortran:f_{i}.F:1:1',
                    status='completed',
                    finished=f'2026-12-14 15:46:{47 + i:02d}',
                )

        snap = watch.collect_snapshot(db_path, recent_units=2000, unit_offset=0)
        st = watch.WatchState(lang='zh', focus='units')

        def _render_frame() -> str:
            buf = io.StringIO()
            Console(file=buf, width=100, height=16, force_terminal=False).print(
                watch.build_interactive_layout(snap, state=st, width=100, height=16)
            )
            return buf.getvalue()

        frames: list[str] = [_render_frame()]
        assert st.tree_total_lines > st.viewport_height
        max_offset = st.tree_total_lines - st.viewport_height

        seen_global = False
        seen_reentry = False
        for _ in range(st.tree_total_lines):
            if st.unit_offset >= max_offset:
                break
            watch.apply_watch_key(
                st,
                'j',
                units_total=snap['units_total'],
                tools_total=0,
                viewport_height=st.viewport_height,
            )
            out = _render_frame()
            frames.append(out)
            if '全局' in out:
                seen_global = True
            if 'netcdf_fortran（重入）' in out:
                seen_reentry = True

        assert st.unit_offset == max_offset
        assert seen_global
        assert seen_reentry
        full_tree_txt = '\n'.join(frames)
        assert full_tree_txt.index('netcdf_fortran') < full_tree_txt.index('全局') < full_tree_txt.index('netcdf_fortran（重入）')
        assert len(frames) > 1

    def test_interactive_layout_renders_scrollbar_moving_with_scroll(self, tmp_path: Path):
        top_bar = watch._build_scrollbar_text(0, 10, 100, 10).plain.splitlines()
        bot_bar = watch._build_scrollbar_text(90, 10, 100, 10).plain.splitlines()
        assert '█' in top_bar[0] and '░' in top_bar[-1]
        assert '░' in bot_bar[0] and '█' in bot_bar[-1]

        db_path = tmp_path / 'state.db'
        with store.Store(db_path) as s:
            for i in range(18):
                s.units.start(
                    f'edd:step_{i:02d}:build_demo',
                    workflow_id='EDD主流程-demo-续跑-1214_160000',
                    kind='convert',
                    started=f'2026-12-14 16:00:{i:02d}',
                )
                s.units.finish(
                    f'edd:step_{i:02d}:build_demo',
                    status='completed',
                    finished=f'2026-12-14 16:00:{i:02d}',
                )

        snap = watch.collect_snapshot(db_path, recent_units=200, unit_offset=0)
        st_top = watch.WatchState(lang='zh', focus='units', unit_offset=0)
        buf_top = io.StringIO()
        Console(file=buf_top, width=100, height=20, force_terminal=False).print(
            watch.build_interactive_layout(snap, state=st_top, width=100, height=20)
        )
        top_lines = buf_top.getvalue().splitlines()
        assert len(top_lines) == 20

        st_bot = watch.WatchState(
            lang='zh',
            focus='units',
            unit_offset=max(0, st_top.tree_total_lines - st_top.viewport_height),
        )
        buf_bot = io.StringIO()
        Console(file=buf_bot, width=100, height=20, force_terminal=False).print(
            watch.build_interactive_layout(snap, state=st_bot, width=100, height=20)
        )
        bot_lines = buf_bot.getvalue().splitlines()
        assert len(bot_lines) == 20

        top_thumb_idx = next(idx for idx, line in enumerate(top_lines) if '█' in line)
        bot_thumb_idx = next(idx for idx, line in enumerate(bot_lines) if '█' in line)
        assert any('░' in line for line in top_lines)
        assert bot_thumb_idx > top_thumb_idx

    def test_category_color_styles_and_ansi_distinction(self):
        wf_styles = {watch._wf_layer_style(lvl) for lvl in (0, 1, 2, 3)}
        assert len(wf_styles) == 4

        unit_styles = {
            watch._unit_category_style('tdd:fix:gap_a:1', 'tdd_agent_fix'),
            watch._unit_category_style('fix:et_agent:demo:a.f90:1:1', 'et_agent'),
            watch._unit_category_style('tdd:commit:gap_a:1', 'tdd_commit_src'),
            watch._unit_category_style('tdd:fullreg:gap_a:h', 'tdd_full_regression'),
            watch._unit_category_style('tdd:targeted:gap_a:h', 'tdd_targeted_verify'),
            watch._unit_category_style('edd:convert:demo', 'u_convert_candidates'),
            watch._unit_category_style('edd:sweep_build:demo:h:1', 'u_sweep_build_all_cpp'),
            watch._unit_category_style('tdd:gitguard:gap_a:1:h', 'tdd_git_guard'),
        }
        assert len(unit_styles) == 8

        assert watch._unit_category_meta('edd:baseline_build:demo:h:0', 'u_baseline_build', 'en') == (
            'Build',
            'bright_blue',
        )
        assert watch._unit_category_meta('edd:baseline_bench:demo:h', 'u_baseline_bench_apply', 'en') == (
            'Verify',
            'bright_yellow',
        )
        assert watch._unit_category_meta('bisect:final_probe:demo:h', 'u_bisect_final_probe', 'en') == (
            'Verify',
            'bright_yellow',
        )

        st_styles = {
            watch._status_style('running', is_active=True),
            watch._status_style('completed', is_active=False),
            watch._status_style('failed', is_active=False),
            watch._status_style('aborted', is_active=False),
        }
        assert len(st_styles) == 4

        tool_styles = {
            watch._tool_name_style('command_execution'),
            watch._tool_name_style('read_file'),
            watch._tool_name_style('file_change'),
            watch._tool_name_style('call_mcp_tool'),
            watch._tool_name_style('manage_task'),
        }
        assert len(tool_styles) == 5

        units = [
            {
                'unit_key': 'edd:convert:demo',
                'workflow_id': 'EDD主流程-demo-续跑-1214_154500',
                'corpus': 'demo',
                'stage': 'convert',
                'kind': 'convert',
                'status': 'completed',
                'finished': '2026-12-14 15:45:10',
            },
            {
                'unit_key': 'fix:et_agent:demo:a.f90:1:1',
                'workflow_id': 'EDD↳提取-demo-转换失败-a-第1轮-154500',
                'parent_workflow_id': 'EDD主流程-demo-续跑-1214_154500',
                'corpus': 'demo',
                'stage': 'convert',
                'kind': 'et_agent',
                'status': 'failed',
                'finished': '2026-12-14 15:45:15',
            },
            {
                'unit_key': 'tdd:fix:gap_a:1',
                'workflow_id': 'EDD↳提取↳TDD-demo-gap_a-第1轮-154500',
                'parent_workflow_id': 'EDD↳提取-demo-转换失败-a-第1轮-154500',
                'corpus': 'demo',
                'stage': 'convert',
                'kind': 'tdd_fix',
                'status': 'running',
                'elapsed_s': 12.0,
            },
        ]
        tree_zh = watch._build_workflow_tree(units, active_keys={'tdd:fix:gap_a:1'}, lang='zh')
        tree_en = watch._build_workflow_tree(units, active_keys={'tdd:fix:gap_a:1'}, lang='en')

        buf_plain = io.StringIO()
        Console(file=buf_plain, width=140, force_terminal=False).print(tree_zh)
        plain = buf_plain.getvalue()
        assert '[F2C转译]' in plain
        assert '[Agent提取]' in plain
        assert '[Agent修复]' in plain

        buf_en = io.StringIO()
        Console(file=buf_en, width=140, force_terminal=False).print(tree_en)
        plain_en = buf_en.getvalue()
        import re
        assert not re.search(r'[\u4e00-\u9fff]', plain_en), plain_en
        assert '[Convert]' in plain_en
        assert '[Agent-Extract]' in plain_en
        assert '[Agent-Fix]' in plain_en

        buf_ansi = io.StringIO()
        Console(
            file=buf_ansi,
            width=140,
            force_terminal=True,
            color_system='256',
            no_color=False,  # Explicitly test ANSI output even on NO_COLOR hosts.
        ).print(tree_zh)
        ansi = buf_ansi.getvalue()
        assert '\x1b[' in ansi
        assert '38;5;' in ansi

    def test_format_unit_key_display_strips_long_hashes(self):
        h64a = 'a' * 64
        h64b = 'b' * 64
        h40 = 'c' * 40
        h16 = '49ccd9006725642c'
        assert (
            watch._format_unit_key_display(f'tdd:fullreg:test_gap_bindc:{h64a}:{h64b}')
            == 'tdd:fullreg:test_gap_bindc'
        )
        assert (
            watch._format_unit_key_display(f'tdd:gitguard:test_gap_bindc:1:{h64a}')
            == 'tdd:gitguard:test_gap_bindc:1'
        )
        assert (
            watch._format_unit_key_display(f'edd:sweep_build:build_netcdf_fortran:{h40}:1')
            == 'edd:sweep_build:build_netcdf_fortran:1'
        )
        assert (
            watch._format_unit_key_display(f'edd:stem_bench:build_netcdf_fortran:fortran/m.F90:{h16}')
            == 'edd:stem_bench:build_netcdf_fortran:fortran/m.F90'
        )

    def test_workflow_tree_groups_corpus_into_three_stages(self):
        units = [
            {
                'unit_key': 'edd:convert:build_demo',
                'workflow_id': 'EDD主流程-demo-续跑-1214_154500',
                'corpus': 'demo',
                'stage': 'convert',
                'kind': 'u_convert_candidates',
                'status': 'completed',
                'finished': '2026-12-14 15:45:01',
            },
            {
                'unit_key': 'fix:et_agent:build_demo:a.f90:1:1',
                'workflow_id': 'EDD↳提取-demo-转换失败-a-第1轮-154500',
                'parent_workflow_id': 'EDD主流程-demo-续跑-1214_154500',
                'corpus': 'demo',
                'stage': 'convert',
                'kind': 'et_agent',
                'status': 'completed',
                'finished': '2026-12-14 15:45:02',
            },
            {
                'unit_key': 'tdd:fix:gap_c:1',
                'workflow_id': 'EDD↳提取↳TDD-demo-gap_c-第1轮-154500',
                'parent_workflow_id': 'EDD↳提取-demo-转换失败-a-第1轮-154500',
                'corpus': 'demo',
                'stage': 'convert',
                'kind': 'tdd_agent_fix',
                'status': 'completed',
                'finished': '2026-12-14 15:45:03',
            },
            {
                'unit_key': 'edd:sweep_build:build_demo:1',
                'workflow_id': 'EDD主流程-demo-续跑-1214_154500',
                'corpus': 'demo',
                'stage': 'build',
                'kind': 'u_sweep_build_all_cpp',
                'status': 'completed',
                'finished': '2026-12-14 15:45:04',
            },
            {
                'unit_key': 'fix:et_agent:build_demo:b.f90:1:1',
                'workflow_id': 'EDD↳提取-demo-编译失败-b-第1轮-154500',
                'parent_workflow_id': 'EDD主流程-demo-续跑-1214_154500',
                'corpus': 'demo',
                'stage': 'build',
                'kind': 'et_agent',
                'status': 'completed',
                'finished': '2026-12-14 15:45:05',
            },
            {
                'unit_key': 'tdd:fix:gap_b:1',
                'workflow_id': 'EDD↳提取↳TDD-demo-gap_b-第1轮-154500',
                'parent_workflow_id': 'EDD↳提取-demo-编译失败-b-第1轮-154500',
                'corpus': 'demo',
                'stage': 'build',
                'kind': 'tdd_agent_fix',
                'status': 'completed',
                'finished': '2026-12-14 15:45:06',
            },
            {
                'unit_key': 'edd:stem_bench:build_demo:c.f90',
                'workflow_id': 'EDD主流程-demo-续跑-1214_154500',
                'corpus': 'demo',
                'stage': 'runtime',
                'kind': 'u_stem_bench_classify',
                'status': 'completed',
                'finished': '2026-12-14 15:45:07',
            },
            {
                'unit_key': 'fix:et_agent:build_demo:c.f90:1:1',
                'workflow_id': 'EDD↳提取-demo-运行失败-c-第1轮-154500',
                'parent_workflow_id': 'EDD主流程-demo-续跑-1214_154500',
                'corpus': 'demo',
                'stage': 'runtime',
                'kind': 'et_agent',
                'status': 'completed',
                'finished': '2026-12-14 15:45:08',
            },
            {
                'unit_key': 'tdd:fix:gap_r:1',
                'workflow_id': 'EDD↳提取↳TDD-demo-gap_r-第1轮-154500',
                'parent_workflow_id': 'EDD↳提取-demo-运行失败-c-第1轮-154500',
                'corpus': 'demo',
                'stage': 'runtime',
                'kind': 'tdd_agent_fix',
                'status': 'running',
                'elapsed_s': 5.0,
            },
        ]

        buf_zh = io.StringIO()
        Console(file=buf_zh, width=140, force_terminal=False).print(
            watch._build_workflow_tree(units, active_keys={'tdd:fix:gap_r:1'}, lang='zh')
        )
        out_zh = buf_zh.getvalue()
        i_conv = out_zh.index('① 转译阶段')
        i_build = out_zh.index('② 编译阶段')
        i_run = out_zh.index('③ 运行验证阶段')
        assert i_conv < i_build < i_run
        assert i_conv < out_zh.index('gap_c') < i_build
        assert i_build < out_zh.index('gap_b') < i_run
        assert i_run < out_zh.index('gap_r')

        buf_en = io.StringIO()
        Console(file=buf_en, width=140, force_terminal=False).print(
            watch._build_workflow_tree(units, active_keys={'tdd:fix:gap_r:1'}, lang='en')
        )
        out_en = buf_en.getvalue()
        import re
        assert not re.search(r'[\u4e00-\u9fff]', out_en), out_en
        assert (
            out_en.index('1. F2C Convert')
            < out_en.index('2. C++ Build')
            < out_en.index('3. Runtime Test')
        )

    def test_workflow_tree_uses_explicit_db_parent_and_stage_even_with_same_anchor(self, tmp_path: Path):
        db_path = tmp_path / 'state.db'
        with store.Store(db_path) as s:
            # Both FixWorkflows and both TddWorkflows share the EXACT same anchor '-154500'
            s.units.start(
                'fix:et_agent:build_demo:a.f90:1:1',
                workflow_id='EDD↳提取-demo-转换失败-a-第1轮-154500',
                parent_workflow_id='EDD主流程-demo-续跑-1214_154500',
                corpus='demo',
                stage='convert',
                kind='et_agent',
                started='2026-12-14 15:45:01',
            )
            s.units.start(
                'tdd:fix:gap_conv:1',
                workflow_id='EDD↳提取↳TDD-demo-gap_conv-第1轮-154500',
                parent_workflow_id='EDD↳提取-demo-转换失败-a-第1轮-154500',
                corpus='demo',
                stage='convert',
                kind='tdd_agent_fix',
                started='2026-12-14 15:45:02',
            )
            s.units.start(
                'fix:et_agent:build_demo:b.f90:1:1',
                workflow_id='EDD↳提取-demo-编译失败-b-第1轮-154500',
                parent_workflow_id='EDD主流程-demo-续跑-1214_154500',
                corpus='demo',
                stage='build',
                kind='et_agent',
                started='2026-12-14 15:45:03',
            )
            s.units.start(
                'tdd:fix:gap_bld:1',
                workflow_id='EDD↳提取↳TDD-demo-gap_bld-第1轮-154500',
                parent_workflow_id='EDD↳提取-demo-编译失败-b-第1轮-154500',
                corpus='demo',
                stage='build',
                kind='tdd_agent_fix',
                started='2026-12-14 15:45:04',
            )

        snap = watch.collect_snapshot(db_path, recent_units=20)
        merged, active = watch._merge_tree_units(snap, include_active=True)
        buf = io.StringIO()
        Console(file=buf, width=140, force_terminal=False).print(
            watch._build_workflow_tree(merged, active_keys=active, lang='zh')
        )
        out = buf.getvalue()
        i_conv = out.index('① 转译阶段')
        i_build = out.index('② 编译阶段')
        assert i_conv < out.index('EDD↳提取↳TDD-demo-gap_conv-第1轮-154500') < i_build
        assert i_build < out.index('EDD↳提取↳TDD-demo-gap_bld-第1轮-154500')

    def test_workflow_tree_renders_rounds_and_steps_in_chronological_order(self):
        # Input arrives in reverse-chronological DB order (newest first)
        units = [
            {
                'unit_key': 'tdd:commit:gap_x:1',
                'workflow_id': 'TDD主流程-清空待修队列-1214_150000',
                'kind': 'tdd_commit_src',
                'status': 'completed',
                'started': '2026-12-14 15:02:00',
                'finished': '2026-12-14 15:02:01',
            },
            {
                'unit_key': 'tdd:fix:gap_x:1',
                'workflow_id': 'TDD主流程-清空待修队列-1214_150000',
                'kind': 'tdd_agent_fix',
                'status': 'completed',
                'started': '2026-12-14 15:00:00',
                'finished': '2026-12-14 15:01:00',
            },
            {
                'unit_key': 'fix:et_agent:build_demo:b.f90:2:1',
                'workflow_id': 'EDD↳提取-demo-编译失败-b-第2轮-160000',
                'corpus': 'demo',
                'stage': 'build',
                'kind': 'et_agent',
                'status': 'completed',
                'started': '2026-12-14 16:05:00',
                'finished': '2026-12-14 16:06:00',
            },
            {
                'unit_key': 'fix:et_agent:build_demo:b.f90:1:1',
                'workflow_id': 'EDD↳提取-demo-编译失败-b-第1轮-160000',
                'corpus': 'demo',
                'stage': 'build',
                'kind': 'et_agent',
                'status': 'completed',
                'started': '2026-12-14 16:00:00',
                'finished': '2026-12-14 16:01:00',
            },
        ]
        buf = io.StringIO()
        Console(file=buf, width=140, force_terminal=False).print(
            watch._build_workflow_tree(units, active_keys=set(), lang='zh')
        )
        out = buf.getvalue()
        assert out.index('第1轮') < out.index('第2轮')
        assert out.index('修改 src/ 修复 gap_x') < out.index('提交 src/ 修复 gap_x')

    def test_workflow_tree_nests_fix_under_triggering_attempt_unit(self, tmp_path: Path):
        db_path = tmp_path / 'state.db'
        with store.Store(db_path) as s:
            s.units.start(
                'edd:convert:build_demo:abc',
                workflow_id='EDD主流程-demo-1214_150000',
                corpus='demo',
                stage='convert',
                kind='u_convert_candidates',
                started='2026-12-14 15:00:00',
            )
            s.units.finish('edd:convert:build_demo:abc', status='completed', finished='2026-12-14 15:00:10')
            s.units.start(
                'fix:et_agent:build_demo:a.f90:1:1',
                workflow_id='EDD↳提取-demo-转换失败-a-第1轮-150000',
                parent_workflow_id='EDD主流程-demo-1214_150000',
                parent_unit_key='edd:convert:build_demo:abc',
                corpus='demo',
                stage='convert',
                kind='et_agent',
                started='2026-12-14 15:00:11',
            )
            s.units.start(
                'tdd:fix:gap_a:1',
                workflow_id='EDD↳提取↳TDD-demo-gap_a-第1轮-150000',
                parent_workflow_id='EDD↳提取-demo-转换失败-a-第1轮-150000',
                corpus='demo',
                stage='convert',
                kind='tdd_agent_fix',
                started='2026-12-14 15:00:12',
            )

        snap = watch.collect_snapshot(db_path, recent_units=20)
        merged, active = watch._merge_tree_units(snap, include_active=True)
        buf = io.StringIO()
        Console(file=buf, width=140, force_terminal=False).print(
            watch._build_workflow_tree(merged, active_keys=active, lang='zh')
        )
        out = buf.getvalue()
        lines = out.splitlines()
        conv_line = next(line for line in lines if '全量转译候选文件' in line)
        fix_line = next(line for line in lines if 'EDD↳提取-demo-转换失败-a-第1轮-150000' in line)
        tdd_line = next(line for line in lines if 'EDD↳提取↳TDD-demo-gap_a-第1轮-150000' in line)
        # Child FixWorkflow is strictly more indented than its triggering convert unit,
        # and TddWorkflow is strictly more indented than FixWorkflow.
        assert fix_line.index('EDD') > conv_line.index('[F2C转译]')
        assert tdd_line.index('EDD') > fix_line.index('EDD')

    def test_workflow_tree_interleaves_tdd_chronologically_and_marks_unpassed(self):
        units = [
            {
                'unit_key': 'edd:sweep_build:build_demo:h:1',
                'workflow_id': 'EDD主流程-demo-1214_150000',
                'corpus': 'demo',
                'stage': 'build',
                'kind': 'u_sweep_build_all_cpp',
                'status': 'completed',
                'outcome': 'not_passed',
                'result': {'build_ok': False},
                'started': '2026-12-14 15:00:00',
                'finished': '2026-12-14 15:00:05',
            },
            {
                'unit_key': 'fix:et_commit:build_demo:baseline/baseline:1',
                'workflow_id': 'EDD↳提取-demo-编译失败-baseline-第1轮-150000',
                'parent_workflow_id': 'EDD主流程-demo-1214_150000',
                'parent_unit_key': 'edd:sweep_build:build_demo:h:1',
                'corpus': 'demo',
                'stage': 'build',
                'kind': 'et_commit_gap',
                'status': 'completed',
                'started': '2026-12-14 15:00:10',
                'finished': '2026-12-14 15:00:11',
            },
            {
                'unit_key': 'tdd:fix:gap_z:1',
                'workflow_id': 'EDD↳提取↳TDD-demo-gap_z-第1轮-150000',
                'parent_workflow_id': 'EDD↳提取-demo-编译失败-baseline-第1轮-150000',
                'corpus': 'demo',
                'stage': 'build',
                'kind': 'tdd_agent_fix',
                'status': 'completed',
                'started': '2026-12-14 15:00:12',
                'finished': '2026-12-14 15:01:00',
            },
            {
                'unit_key': 'fix:et_verify_tdd:build_demo:baseline/baseline:1:gap_z',
                'workflow_id': 'EDD↳提取-demo-编译失败-baseline-第1轮-150000',
                'parent_workflow_id': 'EDD主流程-demo-1214_150000',
                'parent_unit_key': 'edd:sweep_build:build_demo:h:1',
                'corpus': 'demo',
                'stage': 'build',
                'kind': 'et_verify_tdd',
                'status': 'completed',
                'started': '2026-12-14 15:01:01',
                'finished': '2026-12-14 15:01:02',
            },
        ]
        buf_zh = io.StringIO()
        Console(file=buf_zh, width=140, force_terminal=False).print(
            watch._build_workflow_tree(units, active_keys=set(), lang='zh')
        )
        out_zh = buf_zh.getvalue()
        assert '未通过' in out_zh
        assert out_zh.index('提交 gap 用例') < out_zh.index('EDD↳提取↳TDD') < out_zh.index('确认 TDD 已关闭')

        buf_en = io.StringIO()
        Console(file=buf_en, width=140, force_terminal=False).print(
            watch._build_workflow_tree(units, active_keys=set(), lang='en')
        )
        out_en = buf_en.getvalue()
        assert 'not passed' in out_en

    def test_stage_gate_milestones_render_in_zh_and_en(self):
        units = [
            {
                'unit_key': 'edd:stage_pass:demo:convert',
                'workflow_id': 'EDD主流程-demo-1215_010000',
                'corpus': 'demo',
                'stage': 'convert',
                'kind': 'stage_gate',
                'status': 'completed',
                'result': {'passed': True, 'stage': 'convert', 'n_pass': 85, 'n_total': 85},
                'started': '2026-12-15 01:00:01',
                'finished': '2026-12-15 01:00:01',
            },
            {
                'unit_key': 'edd:stage_pass:demo:build',
                'workflow_id': 'EDD主流程-demo-1215_010000',
                'corpus': 'demo',
                'stage': 'build',
                'kind': 'stage_gate',
                'status': 'completed',
                'result': {'passed': True, 'stage': 'build', 'n_pass': 85, 'n_total': 85},
                'started': '2026-12-15 01:00:02',
                'finished': '2026-12-15 01:00:02',
            },
            {
                'unit_key': 'edd:stage_pass:demo:runtime',
                'workflow_id': 'EDD主流程-demo-1215_010000',
                'corpus': 'demo',
                'stage': 'runtime',
                'kind': 'stage_gate',
                'status': 'completed',
                'result': {'passed': True, 'stage': 'runtime', 'n_pass': 85, 'n_total': 85},
                'started': '2026-12-15 01:00:03',
                'finished': '2026-12-15 01:00:03',
            },
        ]
        buf_zh = io.StringIO()
        Console(file=buf_zh, width=140, force_terminal=False).print(
            watch._build_workflow_tree(units, active_keys=set(), lang='zh')
        )
        out_zh = buf_zh.getvalue()
        assert out_zh.count('[阶段通过]') == 3
        assert '✓ 转译阶段全部通过 (85/85)' in out_zh
        assert '✓ 全 C++ 编译全部通过 (85/85)' in out_zh
        assert '✓ 运行验证全部通过 (85/85 PASS)' in out_zh

        buf_en = io.StringIO()
        Console(file=buf_en, width=140, force_terminal=False).print(
            watch._build_workflow_tree(units, active_keys=set(), lang='en')
        )
        out_en = buf_en.getvalue()
        assert out_en.count('[Stage Pass]') == 3
        assert '✓ Convert stage passed (85/85)' in out_en
        assert '✓ All-C++ build stage passed (85/85)' in out_en
        assert '✓ Runtime verification passed (85/85 PASS)' in out_en

    def test_projection_and_watch_layer_separation(self):
        from edd import projection
        from util import check_watch_presentation_only

        proj_src = Path(projection.__file__).read_text(encoding='utf-8')
        assert 'rich' not in proj_src
        assert check_watch_presentation_only.check_file(Path(watch.__file__)) == []

        # Negative checks: AST gate deterministically catches DB/JSON/structural leaks.
        for bad_src in (
            'import sqlite3\n',
            'import json\n',
            'from . import store\n',
            "def f(u): return u.get('result_json')\n",
            "def f(u): return u.get('parent_workflow_id')\n",
            "def f(c): return c.startswith('build_')\n",
            "Q = 'SELECT * FROM units'\n",
            'def _is_unit_business_failed(): pass\n',
        ):
            assert check_watch_presentation_only.check_source(bad_src), bad_src

        tree_data = projection.build_workflow_tree_data(
            [
                {
                    'unit_key': 'edd:convert:demo',
                    'workflow_id': 'EDD主流程-demo-1215_000000',
                    'corpus': 'demo',
                    'stage': 'convert',
                    'status': 'completed',
                    'outcome': 'ok',
                    'started': '2026-12-15 00:00:01',
                }
            ],
            active_keys=set(),
            corpora={'demo': {'total': 5}},
        )
        assert len(tree_data) == 1
        assert tree_data[0]['corpus'] == 'demo'
        assert tree_data[0]['total'] == 5
        assert tree_data[0]['stages'][0]['stage'] == 'convert'

    def test_control_signal_recorded_and_rendered(self, tmp_path: Path):
        from orch.cli import _record_control_signal

        db_path = tmp_path / 'state.db'
        with store.Store(db_path) as s:
            s.stems.set_status('demo', 'a.f90', 'TODO')
            s.units.start(
                'edd:convert:demo',
                workflow_id='EDD主流程-demo-1215_020000',
                corpus='demo',
                stage='convert',
                kind='u_convert_candidates',
                started='2026-12-15 02:00:01',
            )

        _record_control_signal(
            db_path, 'EDD主流程-demo-1215_020000', action='stop', reason='manual pause',
        )
        _record_control_signal(
            db_path, 'EDD主流程-demo-1215_020000', action='abort', reason='hang',
        )

        snap = watch.collect_snapshot(db_path, recent_units=20)
        assert snap['stop_requested'] is not None
        assert snap['stop_requested']['reason'] == 'hang'

        buf_zh = io.StringIO()
        Console(file=buf_zh, width=140, force_terminal=False).print(
            watch._build_workflow_tree(snap['recent_units'], active_keys=set(), lang='zh')
        )
        out_zh = buf_zh.getvalue()
        assert '[控制指令]' in out_zh
        assert '发送暂停指令 (manual pause)' in out_zh
        assert '发送中止指令 (hang)' in out_zh

        buf_en = io.StringIO()
        Console(file=buf_en, width=140, force_terminal=False).print(
            watch._build_workflow_tree(snap['recent_units'], active_keys=set(), lang='en')
        )
        out_en = buf_en.getvalue()
        assert '[Control]' in out_en
        assert 'Send stop signal (manual pause)' in out_en
        assert 'Send abort signal (hang)' in out_en

        # Once the targeted workflow records an aborted unit, stop_requested clears.
        with store.Store(db_path) as s:
            s.units.finish(
                'edd:convert:demo',
                status='aborted',
                finished='2099-01-01 00:00:00',
            )
        snap_after = watch.collect_snapshot(db_path, recent_units=20)
        assert snap_after['stop_requested'] is None


@pytest.mark.parametrize('parent,finished,cleared', [
    ('edd-parent', '2099-01-01 00:00:00', True),
    ('other-parent', '2099-01-01 00:00:00', False),
    ('edd-parent', '2000-01-01 00:00:00', False),
])
def test_stop_banner_tracks_target_child_abort(tmp_path, parent, finished, cleared):
    from orch.cli import _record_control_signal

    db_path = tmp_path / 'state.db'
    with store.Store(db_path) as s:
        s.units.start('child-unit', workflow_id='fix-child', parent_workflow_id=parent)
    _record_control_signal(db_path, 'edd-parent', action='abort', reason='test')
    with store.Store(db_path) as s:
        s.units.finish('child-unit', status='aborted', finished=finished)
    assert (watch.collect_snapshot(db_path)['stop_requested'] is None) is cleared


def test_stop_banner_ignores_unrelated_finish(tmp_path):
    from orch.cli import _record_control_signal

    db = tmp_path / 'state.db'
    with store.Store(db) as s:
        s.units.start('child', workflow_id='fix', parent_workflow_id='edd')
    _record_control_signal(db, 'edd', action='stop')
    with store.Store(db) as s:
        events.emit_unit_finish(events.EventSink(store=s, workflow_id='other'), 'x', status='aborted')
        assert watch.collect_snapshot(db)['stop_requested'] is not None
        events.emit_unit_finish(events.EventSink(store=s, workflow_id='fix'), 'child', status='paused')
        for n in range(6):
            events.emit_unit_finish(events.EventSink(store=s, workflow_id='other'), str(n))
        assert watch.collect_snapshot(db)['stop_requested'] is None


def test_setup_stage_precedes_convert_and_rowid_breaks_same_second_ties(tmp_path: Path):
    """Setup/origin units render under 'setup' before 'convert' (never premature 'build'),
    and same-second units keep insertion (rowid) order instead of unit_key alphabetical order."""
    from edd import projection

    db = tmp_path / 'state.db'
    with store.Store(db) as s:
        s.stems.set_status('demo', 'a.F', 'TODO')
        for uk, kind, stage, st_time, fin_time in (
            ('edd:origin:demo:1:abc', 'u_edd_ensure_origin', 'setup', '2026-12-15 15:52:06', '2026-12-15 15:52:07'),
            ('edd:convert:demo:1:xyz', 'u_convert_candidates', 'convert', '2026-12-15 15:52:08', '2026-12-15 15:52:10'),
        ):
            s.units.start(uk, workflow_id='EDD主流程-demo-1215_155206', corpus='demo', stage=stage, kind=kind, started=st_time)
            s.units.finish(uk, status='completed', outcome='ok', finished=fin_time)

        # Insert 4 verify/commit units within the exact same second; alphabetically 'et_commit' < 'et_struct'.
        for uk, kind in (
            ('fix:et_struct:demo:a.F:1:1', 'u_et_verify_structure'),
            ('fix:et_fsafe:demo:a.F:1:1:sig', 'u_et_verify_fortran_safe'),
            ('fix:et_fails:demo:a.F:1:1:sig', 'u_et_verify_fails'),
            ('fix:et_commit:demo:a.F:1', 'u_et_commit_gap'),
        ):
            s.units.start(
                uk,
                workflow_id='EDD↳提取-demo-转换失败-a-第1轮-155206',
                parent_workflow_id='EDD主流程-demo-1215_155206',
                parent_unit_key='edd:convert:demo:1:xyz',
                corpus='demo',
                stage='convert',
                kind=kind,
                started='2026-12-15 15:56:08',
            )
            s.units.finish(uk, status='completed', outcome='ok', finished='2026-12-15 15:56:08')

    snap = watch.collect_snapshot(db, recent_units=50)
    tree = projection.build_workflow_tree_data(
        snap['recent_units'], active_keys=set(), corpora=snap['corpora'],
    )
    assert [st_blk['stage'] for st_blk in tree[0]['stages']] == ['setup', 'convert']

    fix_wf = tree[0]['stages'][1]['workflows'][0]['entries'][0]['children'][0]
    kinds = [entry['unit']['kind'] for entry in fix_wf['entries']]
    assert kinds == [
        'u_et_verify_structure',
        'u_et_verify_fortran_safe',
        'u_et_verify_fails',
        'u_et_commit_gap',
    ]

    buf = io.StringIO()
    Console(file=buf, width=140, force_terminal=False).print(
        watch._build_workflow_tree(snap['recent_units'], active_keys=set(), corpora=snap['corpora'], lang='zh')
    )
    rendered = buf.getvalue()
    assert '⓪ 前置准备' in rendered
    assert '② 编译阶段' not in rendered
    assert rendered.index('用例结构校验') < rendered.index('Fortran 安全校验') < rendered.index('确认可复现失败') < rendered.index('提交 gap 用例')


def test_state_aware_heartbeat_projection_and_render(tmp_path: Path):
    """make_heartbeat_cb -> projection.collect_snapshot -> render_status_text & _render_progress_panel."""
    db = tmp_path / 'state.db'
    with store.Store(db) as s:
        sink = events.EventSink(store=s, run_id='r-hb', unit_key='tdd:fix:demo:1')
        cb = events.make_heartbeat_cb(sink)
        cb(HeartbeatInfo(
            elapsed_s=22.5,
            last_tool_call='Bash',
            output_lines=10,
            output_bytes=512,
            idle_s=7.5,
            in_flight_tool='Bash',
            tool_calls=3,
            state='running_tool',
        ))

    snap = watch.collect_snapshot(db)
    hb = snap['latest_heartbeat']
    assert hb is not None
    assert hb['state'] == 'running_tool'
    assert hb['in_flight_tool'] == 'Bash'
    assert hb['idle_s'] == 7.5
    assert hb['tool_calls'] == 3

    status_txt = watch.render_status_text(snap)
    assert 'state=running_tool(Bash)' in status_txt
    assert 'idle=7.5s' in status_txt
    assert 'tools=3' in status_txt

    for lang, expected in (
        ('zh', ('状态=工具中(Bash)', '静默=7.5s', '工具数=3')),
        ('en', ('state=running_tool(Bash)', 'idle=7.5s', 'tools=3')),
    ):
        buf = io.StringIO()
        Console(file=buf, width=160, force_terminal=False).print(
            watch._render_progress_panel(snap, lang)
        )
        panel_out = buf.getvalue()
        for token in expected:
            assert token in panel_out


def test_chronological_segments_lifecycle_and_crashed_render(tmp_path: Path):
    """a -> Global -> a (re-entry) order, wf_enter/wf_exit, crashed label, and retried unit rows."""
    db = tmp_path / 'state.db'
    with store.Store(db) as s:
        s.units.start(
            'wf:enter:edd-a-1:r1', workflow_id='EDD主流程-proj_a-1215_100000',
            corpus='proj_a', stage='setup', kind='wf_enter', started='2026-12-15 10:00:00',
        )
        s.units.finish(
            'wf:enter:edd-a-1:r1', status='completed', outcome='ok',
            result={'phase': 'enter', 'workflow_type': 'edd', 'reentry': False, 'action': 'allcpp', 'agent': 'claude'},
            finished='2026-12-15 10:00:00',
        )
        id1 = s.units.start(
            'fix:et_agent:proj_a:a.F:1:1', workflow_id='EDD主流程-proj_a-1215_100000',
            corpus='proj_a', stage='convert', kind='et_agent', started='2026-12-15 10:01:00',
        )
        s.units.finish(
            'fix:et_agent:proj_a:a.F:1:1', exec_id=id1, status='crashed',
            finished='2026-12-15 10:02:00',
        )

        # Standalone global TDD in between
        s.units.start(
            'wf:enter:tdd-1:r2', workflow_id='TDD主流程-清空待修队列-1215_110000',
            corpus='', stage='', kind='wf_enter', started='2026-12-15 11:00:00',
        )
        s.units.finish(
            'wf:enter:tdd-1:r2', status='completed', outcome='ok',
            result={'phase': 'enter', 'workflow_type': 'tdd', 'reentry': False},
            finished='2026-12-15 11:00:00',
        )

        # Corpus re-entry with same retried unit_key
        s.units.start(
            'wf:enter:edd-a-2:r3', workflow_id='EDD主流程-proj_a-续跑-1215_120000',
            corpus='proj_a', stage='setup', kind='wf_enter', started='2026-12-15 12:00:00',
        )
        s.units.finish(
            'wf:enter:edd-a-2:r3', status='completed', outcome='ok',
            result={'phase': 'enter', 'workflow_type': 'edd', 'reentry': True, 'action': 'resume', 'agent': 'claude'},
            finished='2026-12-15 12:00:00',
        )
        id2 = s.units.start(
            'fix:et_agent:proj_a:a.F:1:1', workflow_id='EDD主流程-proj_a-续跑-1215_120000',
            corpus='proj_a', stage='convert', kind='et_agent', started='2026-12-15 12:01:00',
        )
        s.units.finish(
            'fix:et_agent:proj_a:a.F:1:1', exec_id=id2, status='completed',
            finished='2026-12-15 12:03:00',
        )
        s.units.start(
            'wf:exit:edd-a-2:r3', workflow_id='EDD主流程-proj_a-续跑-1215_120000',
            corpus='proj_a', stage='convert', kind='wf_exit', started='2026-12-15 12:04:00',
        )
        s.units.finish(
            'wf:exit:edd-a-2:r3', status='paused', outcome='paused',
            result={'phase': 'exit', 'workflow_type': 'edd', 'status': 'paused', 'reason': 'manual stop'},
            finished='2026-12-15 12:04:00',
        )

    snap = watch.collect_snapshot(db, recent_units=50)
    buf_zh = io.StringIO()
    Console(file=buf_zh, width=160, force_terminal=False).print(
        watch._build_workflow_tree(snap['recent_units'], active_keys=set(), lang='zh')
    )
    zh_txt = buf_zh.getvalue()
    assert zh_txt.index('proj_a') < zh_txt.index('全局') < zh_txt.index('proj_a（重入）')
    assert '异常退出' in zh_txt
    assert '启动 (EDD, allcpp, claude)' in zh_txt
    assert '重入 (EDD, resume, claude)' in zh_txt
    assert '退出 (EDD: manual stop)' in zh_txt
    assert zh_txt.count('提炼最小复现 (第1次)') == 2

    buf_en = io.StringIO()
    Console(file=buf_en, width=160, force_terminal=False).print(
        watch._build_workflow_tree(snap['recent_units'], active_keys=set(), lang='en')
    )
    en_txt = buf_en.getvalue()
    assert 'Global' in en_txt and 'proj_a (re-entry)' in en_txt
    assert 'crashed' in en_txt


def test_corpus_progress_distinguishes_conversion_build_and_runtime(tmp_path):
    from edd import projection, store, watch
    path = tmp_path / 'state.db'
    with store.Store(path) as db:
        db.stems.replace_all('sample', {'a': 'PASS', 'b': 'DIFF', 'c': 'BUILD_FAIL',
                                        'd': 'F2C_FAIL', 'e': 'TODO', store.BASELINE_KEY: 'PASS'})
        def progress():
            return projection.collect_snapshot(path)['corpora']['sample']['progress']
        assert progress() == {'convert': 3, 'build': 2, 'runtime': 1}
        eid = db.units.start('conversion', corpus='sample', kind='u_convert_candidates')
        db.units.finish('conversion', exec_id=eid, result={'ok': True})
        assert progress() == {'convert': 4, 'build': 2, 'runtime': 1}
        eid = db.units.start('sweep', corpus='sample', kind='u_sweep_build_all_cpp')
        assert progress() == {'convert': 4, 'build': 2, 'runtime': 1}
        db.units.finish('sweep', exec_id=eid, result={'build_ok': False, 'n_stems': 5})
        assert progress() == {'convert': 4, 'build': 2, 'runtime': 1}
        db.stems.replace_all('sample', {'a': 'PASS', 'b': 'TODO'})
        eid = db.units.start('build', corpus='sample', stage='build', kind='stage_gate')
        db.units.finish('build', exec_id=eid, result={'passed': True, 'n_total': 2})
        assert progress() == {'convert': 2, 'build': 2, 'runtime': 1}
        db.units.start('next', corpus='sample', kind='u_convert_candidates')
        assert progress() == {'convert': 1, 'build': 1, 'runtime': 1}
    for snap in [projection.collect_snapshot(path), {'corpora': {}}]:
        stream = io.StringIO()
        Console(file=stream, width=80, color_system=None).print(watch._render_corpus_table(snap, 'zh'))
        rendered = stream.getvalue()
        assert '语料汇总' in rendered and '待修' not in rendered
        assert rendered.count('┄') >= 3
        if snap['corpora']:
            assert rendered.count('1/2') == rendered.count('50.0%') == 3
        else:
            assert rendered.count('暂无数据') == 3
        for label in ('F2C问题排查进度', 'cpp编译问题排查进度', '运行问题排查进度'):
            assert label in rendered


def test_usage_latest_report_is_scoped_by_run_and_corpus(tmp_path):
    path = tmp_path / 'state.db'
    with _make_store(tmp_path) as db:
        assert watch.collect_snapshot(path)['latest_agent_usage'] is None
        for run, corpus, count in [('r1', 'alpha', 1234), ('r2', 'beta', 55)]:
            db.units.start('reused', workflow_id='wf', run_id=run, kind='et_agent', corpus=corpus)
            db.events.emit('agent.usage', {'backend': 'claude', 'usage': {
                'input_tokens': count, 'output_tokens': 15, 'cache_read_input_tokens': 0,
                'duration_ms': 62000, 'total_cost_usd': 1.237,
            }}, workflow_id='wf', run_id=run, unit_key='reused', ts='2026-12-15 12:00:00')
    assert watch.collect_snapshot(path)['latest_agent_usage']['run_id'] == 'r2'
    assert watch.collect_snapshot(path, corpus='other')['latest_agent_usage'] is None
    snap = watch.collect_snapshot(path, corpus='alpha')
    usage = snap['latest_agent_usage']
    assert usage['input_tokens'] == 1234 and usage['duration_s'] == 62
    assert usage['cache_creation_input_tokens'] is None
    assert usage['cache_read_input_tokens'] == 0
    assert '1,234' in watch.render_status_text(snap)
    for lang, label in [('zh', '最近上报'), ('en', 'Latest usage')]:
        stream = io.StringIO()
        Console(file=stream, width=95, color_system=None).print(watch._render_progress_panel(snap, lang))
        text = stream.getvalue()
        for field in (label, '1,234', 'reused', 'claude', '$1.24', '—'):
            assert field in text


def _render_layout_text(snap: dict, state: watch.WatchState, *, width: int = 120, height: int = 40) -> str:
    buf = io.StringIO()
    cons = Console(file=buf, width=width, height=height, force_terminal=False, color_system=None)
    cons.print(watch.build_interactive_layout(snap, state=state, width=width, height=height))
    return buf.getvalue()


def test_watch_jk_selection_and_event_specific_hover_details(tmp_path: Path):
    db_path = tmp_path / 'state.db'
    with _make_store(tmp_path) as s:
        s.stems.replace_all('demo', {'a.f90': 'PASS', 'b.f90': 'DIFF'})
        wf_id = 'EDD主流程-demo-1216_010000'
        s.units.start(
            'edd:convert:demo:1',
            workflow_id=wf_id,
            run_id='r1',
            corpus='demo',
            stage='convert',
            kind='u_convert_candidates',
            started='2026-12-16 01:00:00',
        )
        s.units.finish(
            'edd:convert:demo:1',
            status='completed',
            finished='2026-12-16 01:00:35',
            result={'n_pass': 8, 'n_total': 10, 'n_fail': 2, 'failed_stems': ['b.f90']},
        )
        et_key = 'fix:et_agent:demo:b:1'
        s.units.start(
            et_key,
            workflow_id=wf_id,
            run_id='r1',
            corpus='demo',
            stage='build',
            kind='et_agent',
            started='2026-12-16 01:01:00',
        )
        s.events.emit(
            'agent.tool_call',
            {'backend': 'claude', 'tool_name': 'Read', 'tool_call_id': 'c1', 'tool_input': {'file_path': 'b.f90'}},
            workflow_id=wf_id, run_id='r1', unit_key=et_key, ts='2026-12-16 01:01:10',
        )
        s.events.emit(
            'agent.tool_call',
            {'backend': 'claude', 'tool_name': 'Bash', 'tool_call_id': 'c2', 'tool_input': {'command': 'pytest -q'}},
            workflow_id=wf_id, run_id='r1', unit_key=et_key, ts='2026-12-16 01:01:20',
        )
        s.events.emit(
            'agent.usage',
            {'backend': 'claude', 'usage': {'input_tokens': 1500, 'output_tokens': 250, 'cache_read_input_tokens': 100, 'total_cost_usd': 0.45}},
            workflow_id=wf_id, run_id='r1', unit_key=et_key, ts='2026-12-16 01:03:00',
        )
        s.events.emit(
            'unit.heartbeat',
            {'elapsed_s': 125.0, 'last_tool_call': 'Bash', 'output_lines': 42},
            workflow_id=wf_id, run_id='r1', unit_key=et_key, ts='2026-12-16 01:02:50',
        )
        s.units.finish(
            et_key,
            status='completed',
            finished='2026-12-16 01:03:05',
            result={'agent': 'claude'},
        )
        s.units.start(
            'fix:commit_gap:demo:b:1',
            workflow_id=wf_id,
            run_id='r1',
            corpus='demo',
            stage='build',
            kind='et_commit_gap',
            started='2026-12-16 01:03:05',
        )
        s.units.finish(
            'fix:commit_gap:demo:b:1',
            status='completed',
            git_commit='deadbeef123456',
            finished='2026-12-16 01:03:15',
            result={'gap_cases': ['tests/gap_demo_case.f90']},
        )
        s.units.start(
            'tdd:regression:demo:1',
            workflow_id=wf_id,
            run_id='r1',
            corpus='demo',
            stage='build',
            kind='tdd_full_regression',
            started='2026-12-16 01:03:15',
        )
        s.units.finish(
            'tdd:regression:demo:1',
            status='completed',
            finished='2026-12-16 01:04:00',
            result={'n_pass': 95, 'n_total': 95},
        )

    snap = watch.collect_snapshot(db_path, recent_units=50, recent_tools=20)
    st = watch.WatchState(lang='zh', focus='units')

    # Step through selectable tree rows and verify hover content changes per event type
    seen_renders: list[str] = []
    for _ in range(12):
        txt = _render_layout_text(snap, st)
        seen_renders.append(txt)
        watch.apply_watch_key(
            st, 'j',
            units_total=int(snap['units_total']),
            tools_total=int(snap['tool_calls_total']),
        )

    joined = '\n---\n'.join(seen_renders)
    assert '详细信息 (Hover)' in joined
    assert '4m 00s' in joined  # corpus/workflow duration
    assert 'b.f90' in joined  # convert failed_stems
    assert '35.0s' in joined  # convert unit duration
    assert '$0.4500' in joined and '工具调用: 2' in joined  # et_agent usage + tools
    assert '2m 05s' in joined  # et_agent duration
    assert 'tests/gap_demo_case.f90' in joined and 'deadbeef1234' in joined  # et_commit_gap
    assert '95/95' in joined and '45.0s' in joined  # tdd_full_regression

    # English mode: zero leaked CJK except footer l:中文 toggle
    st_en = watch.WatchState(lang='en', focus='units', unit_cursor=0)
    for step_idx in range(len(seen_renders)):
        en_txt = _render_layout_text(snap, st_en)
        stripped = en_txt.replace('l:中文', '')
        cjk = [ch for ch in stripped if '\u4e00' <= ch <= '\u9fff']
        assert not cjk, f'CJK leaked in en units/hover row {step_idx}: {cjk}'
        watch.apply_watch_key(
            st_en, 'j',
            units_total=int(snap['units_total']),
            tools_total=int(snap['tool_calls_total']),
        )


def test_watch_tools_tab_jk_selection_and_hover_full_detail(tmp_path: Path):
    db_path = tmp_path / 'state.db'
    long_cmd = 'python3 scripts_v2/test.py run ' + 'gap_very_long_case_name_' * 5
    with _make_store(tmp_path) as s:
        sink = _populate_store(s)
        on_ev = events.make_agent_event_cb(sink)
        on_ev(StreamEvent(
            kind='tool_call',
            backend='claude',
            tool_name='Edit',
            tool_call_id='tc_3',
            tool_input={'file_path': 'src/lowering/expr.py', 'old_string': 'foo', 'new_string': long_cmd},
        ))

    snap = watch.collect_snapshot(db_path, recent_tools=20)
    st = watch.WatchState(lang='zh', focus='tools')
    frame0 = _render_layout_text(snap, st)
    assert '详细信息 (Hover)' in frame0
    assert 'src/alforce/lowering.py' in frame0

    watch.apply_watch_key(st, 'j', units_total=int(snap['units_total']), tools_total=int(snap['tool_calls_total']))
    frame1 = _render_layout_text(snap, st)
    assert st.tool_cursor == 1
    assert 'scripts_v2/test.py run gap_demo_1' in frame1

    watch.apply_watch_key(st, 'j', units_total=int(snap['units_total']), tools_total=int(snap['tool_calls_total']))
    frame2 = _render_layout_text(snap, st)
    assert st.tool_cursor == 2
    assert 'src/lowering/expr.py' in frame2


def test_watch_overview_tab_jk_highlights_and_toggles_detail(tmp_path: Path):
    db_path = tmp_path / 'state.db'
    with _make_store(tmp_path) as s:
        _populate_store(s)

    snap = watch.collect_snapshot(db_path, recent_units=20, recent_tools=10)
    st = watch.WatchState(lang='zh', focus='page')
    frame0 = _render_layout_text(snap, st)
    assert '详细信息 (Hover)' in frame0
    top_body_lines = [
        ln for ln in frame0.splitlines()
        if '整页总览' in ln and '详细信息 (Hover)' in ln
    ]
    assert top_body_lines, 'Hover panel must sit side-by-side to the right of main panel'
    assert top_body_lines[0].index('详细信息 (Hover)') > top_body_lines[0].index('整页总览')
    assert st.tree_total_lines > 1

    watch.apply_watch_key(st, 'j', units_total=int(snap['units_total']), tools_total=int(snap['tool_calls_total']))
    assert st.unit_cursor == 1

    watch.apply_watch_key(st, 'i', units_total=int(snap['units_total']), tools_total=int(snap['tool_calls_total']))
    assert st.show_detail is False
    frame_hidden = _render_layout_text(snap, st)
    assert '详细信息 (Hover)' not in frame_hidden
