"""Tests for P2b: event persistence, watch/status TUI, webprogress derivation, and log rotation."""

from __future__ import annotations

import io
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
        assert 'build_demo' in out_text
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
        assert payload['corpora']['build_demo']['total'] == 4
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
        assert 'build_demo' in rendered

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
                kind='convert',
                started='2026-12-14 15:45:01',
            )
            s.units.finish('edd:convert:demo', status='completed', finished='2026-12-14 15:45:10')
            s.units.start(
                'fix:et_agent:demo:a.f90:1:1',
                workflow_id='EDD↳提取-demo-转换失败-a-第1轮-154500',
                kind='et_agent',
                started='2026-12-14 15:45:11',
            )
            s.units.start(
                'tdd:fix:gap_a:1',
                workflow_id='EDD↳提取↳TDD-demo-gap_a-第1轮-154500',
                kind='tdd_fix',
                started='2026-12-14 15:45:12',
            )

        snap = watch.collect_snapshot(db_path, recent_units=20)
        st = watch.WatchState(lang='zh', unit_limit=20, tool_limit=10)

        buf_zh = io.StringIO()
        Console(file=buf_zh, width=140, force_terminal=False).print(watch.build_dashboard(snap, state=st))
        out_zh = buf_zh.getvalue()
        assert '工作流执行树' in out_zh
        assert 'EDD主流程-demo-续跑-1214_154500' in out_zh
        assert 'EDD↳提取-demo-转换失败-a-第1轮-154500' in out_zh
        assert 'EDD↳提取↳TDD-demo-gap_a-第1轮-154500' in out_zh

        # Toggle language live with 'l'
        assert watch.apply_watch_key(st, 'l', units_total=3, tools_total=0) is False
        assert st.lang == 'en'
        buf_en = io.StringIO()
        Console(file=buf_en, width=140, force_terminal=False).print(watch.build_dashboard(snap, state=st))
        out_en = buf_en.getvalue()
        assert 'Workflow Tree' in out_en
        assert 'EDD-demo-resume-1214_154500' in out_en
        assert 'EDD-Fix-demo-convert-a-第1轮-154500' in out_en
        assert 'EDD-Fix-TDD-demo-gap_a-第1轮-154500' in out_en

    def test_apply_watch_key_scrolling_and_quit(self):
        st = watch.WatchState(lang='zh', focus='units', unit_limit=5, tool_limit=5)
        assert watch.apply_watch_key(st, 'j', units_total=20, tools_total=12) is False
        assert st.unit_offset == 1
        watch.apply_watch_key(st, 'd', units_total=20, tools_total=12)
        assert st.unit_offset == 3
        watch.apply_watch_key(st, 'G', units_total=20, tools_total=12)
        assert st.unit_offset == 15
        watch.apply_watch_key(st, 'g', units_total=20, tools_total=12)
        assert st.unit_offset == 0
        watch.apply_watch_key(st, '\t', units_total=20, tools_total=12)
        assert st.focus == 'tools'
        watch.apply_watch_key(st, '\x1b[B', units_total=20, tools_total=12)
        assert st.tool_offset == 1
        assert watch.apply_watch_key(st, 'q', units_total=20, tools_total=12) is True
