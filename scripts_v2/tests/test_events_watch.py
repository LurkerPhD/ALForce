"""Tests for P2b: event persistence, watch/status TUI, webprogress derivation, and log rotation."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from textual.widgets import DataTable, Static, Tree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'util'))

import alforce_cli  # noqa: E402
from agent_runner import HeartbeatInfo  # noqa: E402
from edd import agent as edd_agent  # noqa: E402
from edd import events, projection, runner, state as st, store, supervisor_api, todo_v2, watch, webprogress  # noqa: E402
from flow import run as flow_run  # noqa: E402
from stream_parsers import StreamEvent  # noqa: E402
from util import check_tree_monotonic  # noqa: E402


def _static_text(app: watch.AlforceWatchApp, selector: str) -> str:
    content = app.query_one(selector, Static).content
    return getattr(content, 'plain', str(content))


def _textual_tree_text(tree: Tree) -> str:
    lines: list[str] = []

    def _walk(node, depth: int) -> None:
        if depth >= 0:
            lbl = node.label.plain if hasattr(node.label, 'plain') else str(node.label)
            lines.append(('  ' * depth) + lbl)
        for ch in node.children:
            _walk(ch, depth + 1)

    _walk(tree.root, -1)
    return '\n'.join(lines)


def _render_tree_text(
    units: list[dict],
    *,
    active_keys: set[str] | None = None,
    lang: str = 'zh',
    corpora: dict | None = None,
) -> str:
    ak = active_keys or set()
    active_list = [u for u in units if u.get('unit_key') in ak]
    tree: Tree = Tree('')
    watch._populate_workflow_tree(
        tree,
        {'active_units': active_list, 'recent_units': units, 'corpora': corpora},
        lang=lang,
    )
    check_tree_monotonic.assert_rendered_tree_monotonic(tree)
    return _textual_tree_text(tree)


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

    def test_textual_watch_renders_dashboard_within_latency_budget(self, tmp_path: Path):
        db_path = tmp_path / 'state.db'
        with store.Store(db_path) as s:
            _populate_store(s)

        async def _run() -> tuple[float, str]:
            t0 = time.monotonic()
            app = watch.AlforceWatchApp(db_path, corpus='build_demo', interval=1.0)
            async with app.run_test(size=(120, 36)) as pilot:
                await pilot.pause()
                elapsed = time.monotonic() - t0
                text = '\n'.join([
                    _static_text(app, '#header-bar'),
                    _textual_tree_text(app.query_one('#overview-tree', Tree)),
                    _static_text(app, '#overview-corpus'),
                    _textual_tree_text(app.query_one('#units-tree', Tree)),
                    _static_text(app, '#hover-content'),
                    watch._build_progress_text(app.snapshot, app.lang).plain,
                ])
                await pilot.press('q')
            return elapsed, text

        elapsed, rendered = asyncio.run(_run())
        assert elapsed < 2.0, f'textual watch exceeded 2s latency budget: {elapsed:.3f}s'
        assert 'ALForce Watch' in rendered
        assert 'STOP REQUESTED' in rendered
        assert 'demo' in rendered
        assert '[7/10]' in rendered
        assert 'Bash' in rendered

    def test_cli_status_and_missing_db_plus_textual_watch(self, tmp_path: Path, capsys):
        missing = tmp_path / 'does_not_exist.db'
        rc_st = alforce_cli.main(['status', '--db', str(missing), '--json'])
        assert rc_st == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload['db_exists'] is False
        assert payload['active_units'] == []

        rc_txt = alforce_cli.main(['status', '--db', str(missing)])
        assert rc_txt == 0
        assert 'not found' in capsys.readouterr().out

        async def _check_missing() -> str:
            app = watch.AlforceWatchApp(missing)
            async with app.run_test(size=(100, 24)) as pilot:
                await pilot.pause()
                hdr = _static_text(app, '#header-bar')
                await pilot.press('q')
                return hdr

        assert 'state.db not found' in asyncio.run(_check_missing())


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

        async def _run() -> tuple[str, str]:
            app = watch.AlforceWatchApp(db_path, unit_limit=20, tool_limit=10)
            async with app.run_test(size=(140, 40)) as pilot:
                await pilot.pause()
                out_zh = '\n'.join([
                    _static_text(app, '#header-bar'),
                    _textual_tree_text(app.query_one('#overview-tree', Tree)),
                    _static_text(app, '#overview-corpus'),
                    _textual_tree_text(app.query_one('#units-tree', Tree)),
                    _static_text(app, '#hover-content'),
                    _static_text(app, '#footer-bar'),
                ])
                await pilot.press('l')
                await pilot.pause()
                assert app.lang == 'en'
                out_en = '\n'.join([
                    _static_text(app, '#header-bar'),
                    _textual_tree_text(app.query_one('#overview-tree', Tree)),
                    _static_text(app, '#overview-corpus'),
                    _textual_tree_text(app.query_one('#units-tree', Tree)),
                    _static_text(app, '#hover-content'),
                    _static_text(app, '#footer-bar'),
                ])
                await pilot.press('q')
            return out_zh, out_en

        out_zh, out_en = asyncio.run(_run())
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

        # After pressing 'l': only 'l:中文' toggle hint may contain CJK
        assert 'l:中文' in out_en
        import re
        out_en_body = out_en.replace('l:中文', '')
        assert not re.search(r'[\u4e00-\u9fff]', out_en_body), f'CJK leaked in English mode: {out_en}'
        assert 'demo' in out_en
        assert '1. F2C Convert' in out_en
        assert 'Global' in out_en
        assert 'Global TDD Queue' not in out_en
        assert 'EDD-demo-resume-1214_154500' in out_en
        assert 'EDD-Fix-demo-convert-a-try1-154500' in out_en
        assert 'EDD-Fix-TDD-demo-gap_a-try1-154500' in out_en
        assert 'TDD-drain-queue-1214_155350' in out_en

    def test_textual_watch_navigation_tabs_jk_hover_toggle_and_quit(self, tmp_path: Path):
        db_path = tmp_path / 'state.db'
        with store.Store(db_path) as s:
            _populate_store(s)

        async def _run() -> None:
            app = watch.AlforceWatchApp(db_path, interval=60.0)
            async with app.run_test(size=(120, 36)) as pilot:
                await pilot.pause()
                assert app._active_tab_id() == 'tab-page'
                ov = app.query_one('#overview-tree', Tree)
                first_node = ov.cursor_node
                assert first_node is ov.root.children[0]
                assert first_node.is_expanded is False
                first_node.expand()
                await pilot.pause()
                await pilot.press('j')
                await pilot.pause()
                assert ov.cursor_node is not first_node

                await pilot.press('k')
                await pilot.pause()
                assert ov.cursor_node is first_node

                # Tab cycles tab-page -> tab-units -> tab-tools -> tab-page
                await pilot.press('tab')
                await pilot.pause()
                assert app._active_tab_id() == 'tab-units'
                utree = app.query_one('#units-tree', Tree)
                last_node = utree.cursor_node
                assert last_node is watch._last_expanded_node(utree.root.children[-1])
                await pilot.press('k')
                await pilot.pause()
                assert utree.cursor_node is not last_node
                await pilot.press('j')
                await pilot.pause()
                assert utree.cursor_node is last_node

                await pilot.press('tab')
                await pilot.pause()
                assert app._active_tab_id() == 'tab-tools'
                tbl = app.query_one('#tools-table', DataTable)
                assert tbl.cursor_row == tbl.row_count - 1 == 1
                await pilot.press('k')
                await pilot.pause()
                assert tbl.cursor_row == 0
                await pilot.press('j')
                await pilot.pause()
                assert tbl.cursor_row == 1

                # Toggle hover sidebar with 'i'
                hp = app.query_one('#hover-pane')
                assert not hp.has_class('hidden')
                await pilot.press('i')
                await pilot.pause()
                assert hp.has_class('hidden')
                await pilot.press('i')
                await pilot.pause()
                assert not hp.has_class('hidden')

                footer = _static_text(app, '#footer-bar')
                assert 'Tab/1/2/3' in footer
                assert '1:总览' in footer and '2:工作流树' in footer and '3:工具历史' in footer

                await pilot.press('2')
                await pilot.pause()
                assert app._active_tab_id() == 'tab-units'

                await pilot.press('3')
                await pilot.pause()
                assert app._active_tab_id() == 'tab-tools'

                await pilot.press('1')
                await pilot.pause()
                assert app._active_tab_id() == 'tab-page'
                await pilot.press('q')

        asyncio.run(_run())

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

        async def _run() -> str:
            app = watch.AlforceWatchApp(db_path, unit_limit=2000, interval=60.0)
            async with app.run_test(size=(100, 20)) as pilot:
                await pilot.pause()
                await pilot.press('2')
                await pilot.pause()
                utree = app.query_one('#units-tree', Tree)
                out = _textual_tree_text(utree)
                await pilot.press('G')
                await pilot.pause()
                assert utree.cursor_node is not None
                await pilot.press('q')
                return out

        full_tree_txt = asyncio.run(_run())
        assert '全局' in full_tree_txt
        assert 'netcdf_fortran（重入）' in full_tree_txt
        assert full_tree_txt.index('netcdf_fortran') < full_tree_txt.index('全局') < full_tree_txt.index('netcdf_fortran（重入）')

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
        plain = _render_tree_text(units, active_keys={'tdd:fix:gap_a:1'}, lang='zh')
        assert '[F2C转译]' in plain
        assert '[Agent提取]' in plain
        assert '[Agent修复]' in plain

        plain_en = _render_tree_text(units, active_keys={'tdd:fix:gap_a:1'}, lang='en')
        import re
        assert not re.search(r'[\u4e00-\u9fff]', plain_en), plain_en
        assert '[Convert]' in plain_en
        assert '[Agent-Extract]' in plain_en
        assert '[Agent-Fix]' in plain_en

        from rich.text import Text
        styled = Text.from_markup(watch._format_unit_leaf(units[2], is_active=True, lang='zh'))
        assert len(styled.spans) >= 3
        assert any('deep_pink2' in str(sp.style) for sp in styled.spans)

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

        out_zh = _render_tree_text(units, active_keys={'tdd:fix:gap_r:1'}, lang='zh')
        i_conv = out_zh.index('① 转译阶段')
        i_build = out_zh.index('② 编译阶段')
        i_run = out_zh.index('③ 运行验证阶段')
        assert i_conv < i_build < i_run
        assert i_conv < out_zh.index('gap_c') < i_build
        assert i_build < out_zh.index('gap_b') < i_run
        assert i_run < out_zh.index('gap_r')

        out_en = _render_tree_text(units, active_keys={'tdd:fix:gap_r:1'}, lang='en')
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
        out = _render_tree_text(merged, active_keys=active, lang='zh')
        i_conv = out.index('① 转译阶段')
        i_build = out.index('② 编译阶段')
        assert i_conv < out.index('EDD↳提取↳TDD-demo-gap_conv-第1轮-154500') < i_build
        assert i_build < out.index('EDD↳提取↳TDD-demo-gap_bld-第1轮-154500')

    def test_workflow_tree_renders_rounds_and_steps_in_chronological_order(self):
        # Snapshots arrive with recent_units ordered newest-first, carrying DB id ASC insertion order.
        units = [
            {
                'id': 2,
                'unit_key': 'tdd:commit:gap_x:1',
                'workflow_id': 'TDD主流程-清空待修队列-1214_150000',
                'kind': 'tdd_commit_src',
                'status': 'completed',
                'started': '2026-12-14 15:02:00',
                'finished': '2026-12-14 15:02:01',
            },
            {
                'id': 1,
                'unit_key': 'tdd:fix:gap_x:1',
                'workflow_id': 'TDD主流程-清空待修队列-1214_150000',
                'kind': 'tdd_agent_fix',
                'status': 'completed',
                'started': '2026-12-14 15:00:00',
                'finished': '2026-12-14 15:01:00',
            },
            {
                'id': 4,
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
                'id': 3,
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
        out = _render_tree_text(units, active_keys=set(), lang='zh')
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
        out = _render_tree_text(merged, active_keys=active, lang='zh')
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
        out_zh = _render_tree_text(units, active_keys=set(), lang='zh')
        assert '未通过' in out_zh
        assert out_zh.index('提交 gap 用例') < out_zh.index('EDD↳提取↳TDD') < out_zh.index('确认 TDD 已关闭')

        out_en = _render_tree_text(units, active_keys=set(), lang='en')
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
        out_zh = _render_tree_text(units, active_keys=set(), lang='zh')
        assert out_zh.count('[阶段通过]') == 3
        assert '✓ 转译阶段全部通过 (85/85)' in out_zh
        assert '✓ 全 C++ 编译全部通过 (85/85)' in out_zh
        assert '✓ 运行验证全部通过 (85/85 PASS)' in out_zh

        out_en = _render_tree_text(units, active_keys=set(), lang='en')
        assert out_en.count('[Stage Pass]') == 3
        assert '✓ Convert stage passed (85/85)' in out_en
        assert '✓ All-C++ build stage passed (85/85)' in out_en
        assert '✓ Runtime verification passed (85/85 PASS)' in out_en

    def test_projection_and_watch_layer_separation(self):
        from edd import projection
        from util import check_watch_presentation_only

        proj_src = Path(projection.__file__).read_text(encoding='utf-8')
        assert 'rich' not in proj_src
        assert 'textual' not in proj_src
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
            "kind = 'bisect_batch'\n",
            "kind = 'bisect_layer'\n",
            'def _nest_bisect_entries(): pass\n',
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

        out_zh = _render_tree_text(snap['recent_units'], active_keys=set(), lang='zh')
        assert '[控制指令]' in out_zh
        assert '发送暂停指令 (manual pause)' in out_zh
        assert '发送中止指令 (hang)' in out_zh

        out_en = _render_tree_text(snap['recent_units'], active_keys=set(), lang='en')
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

    rendered = _render_tree_text(snap['recent_units'], active_keys=set(), corpora=snap['corpora'], lang='zh')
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
        panel_out = watch._build_progress_text(snap, lang).plain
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
    zh_txt = _render_tree_text(snap['recent_units'], active_keys=set(), lang='zh')
    assert zh_txt.index('proj_a') < zh_txt.index('全局') < zh_txt.index('proj_a（重入）')
    assert '异常退出' in zh_txt
    assert '启动 (EDD, allcpp, claude)' in zh_txt
    assert '重入 (EDD, resume, claude)' in zh_txt
    assert '退出 (EDD: manual stop)' in zh_txt
    assert zh_txt.count('提炼最小复现 (第1次)') == 2

    en_txt = _render_tree_text(snap['recent_units'], active_keys=set(), lang='en')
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
        rendered = watch._build_corpus_text(snap, 'zh').plain
        assert '语料汇总' in rendered and '待修' not in rendered
        assert rendered.count('┄') >= 3
        if snap['corpora']:
            assert rendered.count('1/2') == rendered.count('50.0%') == 3
        else:
            assert rendered.count('暂无数据') == 3
        for label in ('F2C问题排查进度', 'cpp编译问题排查进度', '运行问题排查进度'):
            assert label in rendered


def test_corpus_progress_counts_fresh_compiled_cpp_objects(tmp_path):
    import os
    from edd import projection, store, watch

    target = tmp_path / 'build_sample'
    cand = target / 'curr' / 'cpp_candidates'
    obj = target / 'curr' / 'obj'

    def _touch(path: Path, mtime: float) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('// gen\n', encoding='utf-8')
        os.utime(path, (mtime, mtime))

    # Ignored helper files
    _touch(cand / 'common_blocks.cpp', 100)
    _touch(obj / 'common_blocks.cpp.o', 200)
    _touch(cand / '.f2c_work' / 'scratch.cpp', 100)
    _touch(obj / '.f2c_work' / 'scratch.cpp.o', 200)

    # 1) Fresh .cpp.o -> counted
    _touch(cand / 'src' / 'fresh.cpp', 100)
    _touch(obj / 'src' / 'fresh.cpp.o', 150)
    # 2) Stale .cpp.o -> NOT counted
    _touch(cand / 'src' / 'stale.cpp', 200)
    _touch(obj / 'src' / 'stale.cpp.o', 150)
    # 3) Dual-ABI: both shards fresh -> counted
    _touch(cand / '_abi_i4_r4' / 'src' / 'dual_ok.cpp', 100)
    _touch(obj / '_abi_i4_r4' / 'src' / 'dual_ok.cpp.o', 110)
    _touch(cand / '_abi_i4_r8' / 'src' / 'dual_ok.cpp', 100)
    _touch(obj / '_abi_i4_r8' / 'src' / 'dual_ok.cpp.o', 110)
    # 4) Dual-ABI: one shard stale -> NOT counted
    _touch(cand / '_abi_i4_r4' / 'src' / 'dual_half.cpp', 100)
    _touch(obj / '_abi_i4_r4' / 'src' / 'dual_half.cpp.o', 110)
    _touch(cand / '_abi_i4_r8' / 'src' / 'dual_half.cpp', 200)
    _touch(obj / '_abi_i4_r8' / 'src' / 'dual_half.cpp.o', 110)
    # 5) object_rule='stem' fallback (.o) -> counted
    _touch(cand / 'src' / 'stem_rule.cpp', 100)
    _touch(obj / 'src' / 'stem_rule.o', 120)

    db_path = tmp_path / 'state.db'
    with store.Store(db_path) as db:
        db.corpus.ensure('sample', target_dir=str(target))
        db.stems.replace_all('sample', {
            'src/fresh.f90': 'TODO',
            'src/stale.f90': 'TODO',
            'src/dual_ok.f90': 'TODO',
            'src/dual_half.f90': 'TODO',
            'src/stem_rule.f90': 'TODO',
        })
        eid = db.units.start('conv', corpus='sample', kind='u_convert_candidates')
        db.units.finish('conv', exec_id=eid, result={'ok': True})

        snap = projection.collect_snapshot(db_path)
        assert snap['corpora']['sample']['progress'] == {
            'convert': 5, 'build': 3, 'runtime': 0,
        }
        dep = snap['corpora']['sample']['dependency_layers']
        assert 'unprocessed' not in dep
        assert (dep['converted'], dep['built'], dep['tested']) == (5, 3, 0)
        states = {
            item['stem']: item['state']
            for layer in dep['layers']
            for item in layer['stems']
        }
        assert states == {
            'src/fresh.f90': 'built',
            'src/stale.f90': 'converted',
            'src/dual_ok.f90': 'built',
            'src/dual_half.f90': 'converted',
            'src/stem_rule.f90': 'built',
        }
        rendered = watch._build_corpus_text(snap, 'zh').plain
        assert 'cpp编译问题排查进度' in rendered
        assert '3/5' in rendered
        assert '未处理' not in rendered
        assert '通过F2C转换 5' in rendered
        assert '通过cpp构建 3' in rendered

        # Bounds invariant: clamped to converted - BUILD_FAIL
        db.stems.replace_all('sample', {
            'src/fresh.f90': 'TODO',
            'src/stale.f90': 'BUILD_FAIL',
            'src/dual_ok.f90': 'TODO',
        })
        snap_clamped = projection.collect_snapshot(db_path)
        assert snap_clamped['corpora']['sample']['progress'] == {
            'convert': 3, 'build': 2, 'runtime': 0,
        }
        assert snap_clamped['corpora']['sample']['dependency_layers']['built'] == 2

        # Active reconversion (scanned=False) must NOT count disk .cpp.o
        db.units.start('conv2', corpus='sample', kind='u_convert_candidates')
        snap_conv = projection.collect_snapshot(db_path)
        assert snap_conv['corpora']['sample']['progress'] == {
            'convert': 1, 'build': 0, 'runtime': 0,
        }
        assert snap_conv['corpora']['sample']['dependency_layers']['built'] == 0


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
    assert usage['pricing_model'] == 'deepseek-flash'
    assert usage['pricing_tier'] == 'off_peak'
    assert usage['reported_cost_usd'] == 1.237
    assert usage['total_cost_cny'] == pytest.approx(0.001294, abs=1e-6)
    assert usage['total_cost_usd'] == pytest.approx(0.000194, abs=1e-6)
    assert '1,234' in watch.render_status_text(snap)
    for lang, expected in [
        ('zh', ('最近上报', '¥0.0013', 'DeepSeek-Flash 谷时')),
        ('en', ('Latest usage', '$0.0002', 'DeepSeek-Flash off-peak')),
    ]:
        text = watch._build_progress_text(snap, lang).plain
        for field in (*expected, '1,234', 'reused', 'claude', '—'):
            assert field in text


def test_deepseek_flash_cost_calculation_cache_hit_and_peak_offpeak(tmp_path):
    from edd import pricing, projection

    path = tmp_path / 'state.db'
    with _make_store(tmp_path) as db:
        db.units.start('u_offpeak', workflow_id='wf', run_id='r1', kind='tdd_agent_fix')
        db.events.emit(
            'agent.usage',
            {
                'backend': 'claude',
                'usage': {
                    'input_tokens': 343690,
                    'cache_read_input_tokens': 19168128,
                    'output_tokens': 197427,
                    'total_cost_usd': 9.1569256,
                },
            },
            workflow_id='wf', run_id='r1', unit_key='u_offpeak', ts='2026-12-16 02:00:54',
        )
        snap_off = projection.collect_snapshot(path)['latest_agent_usage']
        assert snap_off['pricing_model'] == 'deepseek-flash'
        assert snap_off['pricing_label'] == 'DeepSeek-Flash'
        assert snap_off['pricing_tier'] == 'off_peak'
        assert snap_off['reported_cost_usd'] == pytest.approx(9.1569256, rel=1e-6)
        # (343690*1.00 + 19168128*0.02 + 197427*4.00) / 1e6 = 1.51676056 CNY
        assert snap_off['total_cost_cny'] == pytest.approx(1.516761, abs=1e-6)
        assert snap_off['total_cost_usd'] == pytest.approx(0.227514, abs=1e-6)

        # Wednesday peak window (10:30 UTC+8) -> 2x rates
        db.events.emit(
            'agent.usage',
            {
                'backend': 'deepseek',
                'usage': {
                    'prompt_cache_miss_tokens': 343690,
                    'prompt_cache_hit_tokens': 19168128,
                    'completion_tokens': 197427,
                },
            },
            workflow_id='wf', run_id='r1', unit_key='u_offpeak', ts='2026-12-16 10:30:00',
        )
        snap_peak = projection.collect_snapshot(path)['latest_agent_usage']
        assert snap_peak['pricing_tier'] == 'peak'
        assert snap_peak['total_cost_cny'] == pytest.approx(3.033521, abs=1e-6)
        assert snap_peak['total_cost_usd'] == pytest.approx(0.455028, abs=1e-6)

        # Saturday daytime (10:30 UTC+8) -> off-peak
        sat_est = pricing.calculate_token_cost(
            input_tokens=100, output_tokens=10, ts='2026-12-19 10:30:00',
        )
        assert sat_est.tier == 'off_peak'
        assert sat_est.model_id == 'deepseek-flash'

        # Extensibility: load a custom JSON price table with flat rate + cache_write pricing
        custom_table = tmp_path / 'custom_pricing.json'
        custom_table.write_text(
            json.dumps({
                'default_model': 'custom-demo',
                'models': {
                    'custom-demo': {
                        'display_name': 'Custom-Demo',
                        'cny_per_1m': {
                            'standard': {'cache_hit': 1.0, 'cache_miss': 10.0, 'cache_write': 12.0, 'output': 20.0},
                        },
                        'usd_per_1m': {
                            'standard': {'cache_hit': 0.14, 'cache_miss': 1.4, 'cache_write': 1.68, 'output': 2.8},
                        },
                    },
                },
            }),
            encoding='utf-8',
        )
        custom_est = pricing.calculate_token_cost(
            input_tokens=100_000,
            cache_read_input_tokens=500_000,
            cache_creation_input_tokens=50_000,
            output_tokens=50_000,
            ts='2026-12-16 10:30:00',
            model='custom-demo',
            table_path=custom_table,
        )
        assert custom_est.display_name == 'Custom-Demo'
        assert custom_est.tier is None
        # (100k*10 + 500k*1 + 50k*12 + 50k*20) / 1e6 = 3.1 CNY
        assert custom_est.cost_cny == pytest.approx(3.1, abs=1e-6)
        assert custom_est.cost_usd == pytest.approx(0.434, abs=1e-6)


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

    async def _run() -> tuple[list[str], list[str]]:
        app = watch.AlforceWatchApp(db_path, interval=60.0)
        seen_zh: list[str] = []
        seen_en: list[str] = []
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await pilot.press('2')
            await pilot.pause()
            main_pane = app.query_one('#main-pane')
            hover_pane = app.query_one('#hover-pane')
            assert hover_pane.region.x >= main_pane.region.right

            await pilot.press('g')
            await pilot.pause()
            for _ in range(12):
                seen_zh.append(_static_text(app, '#hover-content'))
                await pilot.press('j')
                await pilot.pause()

            await pilot.press('l')
            await pilot.pause()
            await pilot.press('g')
            await pilot.pause()
            for _ in range(12):
                seen_en.append('\n'.join([
                    _static_text(app, '#header-bar'),
                    _textual_tree_text(app.query_one('#units-tree', Tree)),
                    _static_text(app, '#hover-content'),
                    _static_text(app, '#footer-bar'),
                ]))
                await pilot.press('j')
                await pilot.pause()
            await pilot.press('q')
        return seen_zh, seen_en

    seen_zh, seen_en = asyncio.run(_run())
    joined = '\n---\n'.join(seen_zh)
    assert '详细信息 (Hover)' in joined
    assert '4m 00s' in joined
    assert 'b.f90' in joined
    assert '35.0s' in joined
    assert '¥0.0025' in joined and 'DeepSeek-Flash' in joined and '工具调用: 2' in joined
    assert '2m 05s' in joined
    assert 'tests/gap_demo_case.f90' in joined and 'deadbeef1234' in joined
    assert '95/95' in joined and '45.0s' in joined

    for step_idx, en_txt in enumerate(seen_en):
        stripped = en_txt.replace('l:中文', '')
        cjk = [ch for ch in stripped if '\u4e00' <= ch <= '\u9fff']
        assert not cjk, f'CJK leaked in en units/hover row {step_idx}: {cjk}'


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

    async def _run() -> None:
        app = watch.AlforceWatchApp(db_path, interval=60.0)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await pilot.press('3')
            await pilot.pause()
            tbl = app.query_one('#tools-table', DataTable)
            assert tbl.cursor_row == 2
            assert app.query_one('#hover-pane').region.x >= app.query_one('#main-pane').region.right
            h0 = _static_text(app, '#hover-content')
            assert '详细信息 (Hover)' in h0
            assert 'src/lowering/expr.py' in h0

            await pilot.press('k')
            await pilot.pause()
            assert tbl.cursor_row == 1
            assert 'scripts_v2/test.py run gap_demo_1' in _static_text(app, '#hover-content')

            await pilot.press('k')
            await pilot.pause()
            assert tbl.cursor_row == 0
            assert 'src/alforce/lowering.py' in _static_text(app, '#hover-content')
            await pilot.press('q')

    asyncio.run(_run())


def test_watch_overview_tab_jk_highlights_and_toggles_detail(tmp_path: Path):
    db_path = tmp_path / 'state.db'
    with _make_store(tmp_path) as s:
        _populate_store(s)

    async def _run() -> None:
        app = watch.AlforceWatchApp(db_path, interval=60.0)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            main_pane = app.query_one('#main-pane')
            hover_pane = app.query_one('#hover-pane')
            assert not hover_pane.has_class('hidden')
            assert hover_pane.region.x >= main_pane.region.right
            assert '详细信息 (Hover)' in _static_text(app, '#hover-content')

            ov = app.query_one('#overview-tree', Tree)
            n0 = ov.cursor_node
            assert n0 is not None and n0.is_expanded is False
            n0.expand()
            await pilot.pause()
            await pilot.press('j')
            await pilot.pause()
            assert ov.cursor_node is not n0
            assert '依赖层' in _static_text(app, '#hover-content')

            await pilot.press('i')
            await pilot.pause()
            assert hover_pane.has_class('hidden')
            await pilot.press('q')

    asyncio.run(_run())


def test_textual_watch_refresh_preserves_selected_tree_node_and_tool_row(tmp_path: Path):
    db_path = tmp_path / 'state.db'
    with _make_store(tmp_path) as s:
        wf_id = 'EDD主流程-demo-1216_021500'
        for idx in range(5):
            uk = f'edd:stem_build:demo:f_{idx}.f90:1'
            s.units.start(
                uk,
                workflow_id=wf_id,
                run_id='r1',
                corpus='demo',
                stage='build',
                kind='u_stem_build',
                started=f'2026-12-16 02:15:{idx:02d}',
            )
            s.units.finish(uk, status='completed', finished=f'2026-12-16 02:15:{idx:02d}')
            s.events.emit(
                'agent.tool_call',
                {'backend': 'claude', 'tool_name': 'Bash', 'tool_call_id': f'tc_{idx}', 'tool_input': {'command': f'echo step_{idx}'}},
                workflow_id=wf_id,
                run_id='r1',
                unit_key=uk,
                ts=f'2026-12-16 02:15:{idx:02d}',
            )

    async def _run() -> None:
        app = watch.AlforceWatchApp(db_path, interval=60.0)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await pilot.press('2')
            await pilot.pause()
            tree = app.query_one('#units-tree', Tree)
            last_line = tree.cursor_line
            assert last_line >= 5
            for _ in range(4):
                await pilot.press('k')
            await pilot.pause()
            expected_line = tree.cursor_line
            expected_key = tree.cursor_node.data['_node_key']
            expected_hover = _static_text(app, '#hover-content')
            assert 0 < expected_line < last_line

            app.refresh_snapshot()
            await pilot.pause()
            app.refresh_snapshot()
            await pilot.pause()

            assert tree.cursor_line == expected_line
            assert tree.cursor_node is not None
            assert tree.cursor_node.data['_node_key'] == expected_key
            assert _static_text(app, '#hover-content') == expected_hover

            await pilot.press('3')
            await pilot.pause()
            tbl = app.query_one('#tools-table', DataTable)
            assert tbl.cursor_row == 4
            for _ in range(2):
                await pilot.press('k')
            await pilot.pause()
            assert tbl.cursor_row == 2
            expected_tool_hover = _static_text(app, '#hover-content')
            app.refresh_snapshot()
            await pilot.pause()
            assert tbl.cursor_row == 2
            assert _static_text(app, '#hover-content') == expected_tool_hover
            await pilot.press('q')

    asyncio.run(_run())


def test_watch_hover_regression_counts_and_unknown_fallback():
    import re

    full_with_counts = {
        'unit_key': 'tdd:fullreg:test_gap_x:aaa:bbb',
        'kind': 'tdd_full_regression',
        'status': 'completed',
        'outcome': 'completed',
        'attempt': 1,
        'started': '2026-12-16 02:46:49',
        'finished': '2026-12-16 02:51:12',
        'duration_s': 263.0,
        'result': {
            'passed': True,
            'outcome': 'next',
            'reason': '',
            'skipped': False,
            'n_pass': 3580,
            'n_total': 3592,
            'n_fail': 0,
            'n_skip': 12,
            'n_cases': 980,
        },
    }
    zh_full = watch._build_hover_text({'kind': 'unit', 'data': full_with_counts}, lang='zh').plain
    en_full = watch._build_hover_text({'kind': 'unit', 'data': full_with_counts}, lang='en').plain
    assert '测试数量: 3580/3592 (980 用例, 跳过 12)' in zh_full
    assert 'Tests run: 3580/3592 (980 cases, 12 skipped)' in en_full
    assert not re.search(r'[\u4e00-\u9fff]', en_full), en_full

    for ukey, ukind in (
        ('tdd:fullreg:test_gap_legacy:aaa:bbb', 'tdd_full_regression'),
        ('tdd:targeted:test_gap_legacy:aaa:bbb', 'tdd_targeted_verify'),
    ):
        legacy_row = {
            'unit_key': ukey,
            'kind': ukind,
            'status': 'completed',
            'outcome': 'completed',
            'attempt': 1,
            'started': '2026-12-16 02:18:00',
            'finished': '2026-12-16 02:20:00',
            'duration_s': 120.0,
            'result': {'passed': True, 'outcome': 'next', 'reason': '', 'skipped': False},
        }
        zh_leg = watch._build_hover_text({'kind': 'unit', 'data': legacy_row}, lang='zh').plain
        en_leg = watch._build_hover_text({'kind': 'unit', 'data': legacy_row}, lang='en').plain
        assert '测试数量: 未知' in zh_leg
        assert 'Tests run: Unknown' in en_leg
        assert not re.search(r'[\u4e00-\u9fff]', en_leg), en_leg

    guard_row = {
        'unit_key': 'tdd:gitguard:test_gap_legacy:1',
        'kind': 'tdd_git_guard',
        'status': 'completed',
        'outcome': 'completed',
        'attempt': 1,
        'result': {'passed': True, 'outcome': 'next', 'reason': '', 'skipped': False},
    }
    assert '未知' not in watch._build_hover_text({'kind': 'unit', 'data': guard_row}, lang='zh').plain
    assert 'Unknown' not in watch._build_hover_text({'kind': 'unit', 'data': guard_row}, lang='en').plain


def test_watch_tools_defaults_to_latest_preserves_scroll_and_auto_follows(tmp_path: Path):
    db_path = tmp_path / 'state.db'
    with _make_store(tmp_path) as s:
        wf_id = 'EDD主流程-demo-1216_032000'
        s.units.start(
            'tdd:fix:demo_gap:1',
            workflow_id=wf_id,
            run_id='r1',
            corpus='demo',
            stage='build',
            kind='tdd_agent_fix',
            started='2026-12-16 03:20:00',
        )
        for idx in range(60):
            s.events.emit(
                'agent.tool_call',
                {'backend': 'claude', 'tool_name': 'Bash', 'tool_call_id': f'tc_{idx:03d}', 'tool_input': {'command': f'cmd_{idx:03d}'}},
                workflow_id=wf_id,
                run_id='r1',
                unit_key='tdd:fix:demo_gap:1',
                ts=f'2026-12-16 03:20:{idx:02d}',
            )

    def _append_call(idx: int) -> None:
        with store.Store(db_path) as s:
            s.events.emit(
                'agent.tool_call',
                {'backend': 'claude', 'tool_name': 'Read', 'tool_call_id': f'tc_{idx:03d}', 'tool_input': {'file_path': f'f_{idx:03d}.f90'}},
                workflow_id=wf_id,
                run_id='r1',
                unit_key='tdd:fix:demo_gap:1',
                ts=f'2026-12-16 03:21:{idx - 60:02d}',
            )

    async def _run() -> None:
        app = watch.AlforceWatchApp(db_path, interval=60.0, tool_limit=60)
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            # 1) Entering tab 3 defaults to the newest row at the bottom
            await pilot.press('3')
            await pilot.pause()
            tbl = app.query_one('#tools-table', DataTable)
            assert tbl.cursor_row == 59
            assert 'cmd_059' in _static_text(app, '#hover-content')
            assert tbl.scroll_y > 0

            # 2) At latest row at bottom -> new incoming tool call auto-follows (sliding window=60)
            _append_call(60)
            app.refresh_snapshot()
            await pilot.pause()
            assert tbl.cursor_row == 59
            assert 'f_060.f90' in _static_text(app, '#hover-content')

            # 3) Move away from bottom (cursor up + manual scroll) -> stays pinned, never snaps to 0
            for _ in range(10):
                await pilot.press('k')
            await pilot.pause()
            pinned_row = tbl.cursor_row
            pinned_hover = _static_text(app, '#hover-content')
            # Simulate mouse wheel scrolling away while cursor stays on pinned_row
            tbl.scroll_to(y=5.0, animate=False)
            await pilot.pause()
            app.refresh_snapshot()
            await pilot.pause()
            assert tbl.cursor_row == pinned_row
            assert tbl.scroll_y == pytest.approx(5.0, abs=1.0)

            # Even when a new item arrives and shifts window, pinned key + viewport remain stable
            _append_call(61)
            app.refresh_snapshot()
            await pilot.pause()
            assert tbl.cursor_row == pinned_row - 1
            assert _static_text(app, '#hover-content') == pinned_hover
            assert tbl.scroll_y == pytest.approx(4.0, abs=1.0)
            await pilot.press('q')

    asyncio.run(_run())


def test_watch_workflow_trees_default_to_latest_and_auto_follow(tmp_path: Path):
    db_path = tmp_path / 'state.db'
    wf_id = 'EDD主流程-demo-1216_033000'
    with _make_store(tmp_path) as s:
        for idx in range(30):
            uk = f'edd:stem_build:demo:f_{idx:02d}.f90:1'
            s.units.start(
                uk,
                workflow_id=wf_id,
                run_id='r1',
                corpus='demo',
                stage='build',
                kind='u_stem_build',
                started=f'2026-12-16 03:30:{idx:02d}',
            )
            s.units.finish(uk, status='completed', finished=f'2026-12-16 03:30:{idx:02d}')

    def _add_unit(idx: int) -> None:
        with store.Store(db_path) as s:
            uk = f'edd:stem_build:demo:f_{idx:02d}.f90:1'
            s.units.start(
                uk,
                workflow_id=wf_id,
                run_id='r1',
                corpus='demo',
                stage='build',
                kind='u_stem_build',
                started=f'2026-12-16 03:31:{idx - 30:02d}',
            )
            s.units.finish(uk, status='completed', finished=f'2026-12-16 03:31:{idx - 30:02d}')

    async def _run() -> None:
        app = watch.AlforceWatchApp(db_path, interval=60.0)
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            # 1) Switching to tab 2 opens at the latest unit at bottom
            await pilot.press('2')
            await pilot.pause()
            utree = app.query_one('#units-tree', Tree)
            assert utree.cursor_node is watch._last_expanded_node(utree.root.children[-1])
            assert 'f_29.f90' in _static_text(app, '#hover-content')
            assert utree.scroll_y > 0

            # 2) While pinned at latest + bottom, new incoming unit auto-follows
            _add_unit(30)
            app.refresh_snapshot()
            await pilot.pause()
            assert utree.cursor_node is watch._last_expanded_node(utree.root.children[-1])
            assert 'f_30.f90' in _static_text(app, '#hover-content')

            # 4) Moving away from bottom locks selection + viewport even when another unit arrives
            for _ in range(10):
                await pilot.press('k')
            await pilot.pause()
            pinned_key = utree.cursor_node.data['_node_key']
            pinned_hover = _static_text(app, '#hover-content')
            utree.scroll_to(y=2.0, animate=False)
            await pilot.pause()
            _add_unit(31)
            app.refresh_snapshot()
            await pilot.pause()
            assert utree.cursor_node.data['_node_key'] == pinned_key
            assert _static_text(app, '#hover-content') == pinned_hover
            assert utree.scroll_y == pytest.approx(2.0, abs=1.0)
            await pilot.press('q')

    asyncio.run(_run())


def test_watch_ctrl_u_d_half_page_navigation_and_esc_quit(tmp_path: Path):
    db_path = tmp_path / 'state.db'
    wf_id = 'EDD主流程-demo-续跑-1216_163000'
    with store.Store(db_path) as s:
        for idx in range(40):
            uk = f'edd:stem_build:demo:item_{idx:02d}.f90:1'
            s.units.start(
                uk,
                workflow_id=wf_id,
                run_id='r1',
                corpus='demo',
                stage='build',
                kind='u_stem_build',
                started=f'2026-12-16 16:00:{idx:02d}',
            )
            s.units.finish(uk, status='completed', finished=f'2026-12-16 16:00:{idx:02d}')
            s.events.emit(
                'agent.tool_call',
                {'backend': 'claude', 'tool_name': f'Tool_{idx:02d}', 'tool_input': {'path': f'f{idx}.f90'}},
                unit_key=uk,
                ts=f'2026-12-16 16:00:{idx:02d}',
            )

    async def _run() -> None:
        app = watch.AlforceWatchApp(db_path, interval=60.0)
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            footer = _static_text(app, '#footer-bar')
            assert 'Ctrl-u/d' in footer
            assert 'q/Esc' in footer

            await pilot.press('2')
            await pilot.pause()
            utree = app.query_one('#units-tree', Tree)
            await pilot.press('g')
            await pilot.pause()
            start_line = utree.cursor_line
            assert start_line == 0
            await pilot.press('ctrl+d')
            await pilot.pause()
            down_line = utree.cursor_line
            assert down_line > start_line + 1
            await pilot.press('ctrl+u')
            await pilot.pause()
            assert utree.cursor_line == 0

            await pilot.press('3')
            await pilot.pause()
            tbl = app.query_one('#tools-table', DataTable)
            await pilot.press('g')
            await pilot.pause()
            assert tbl.cursor_row == 0
            await pilot.press('ctrl+d')
            await pilot.pause()
            down_row = tbl.cursor_row
            assert down_row > 1
            assert f'Tool_{down_row:02d}' in _static_text(app, '#hover-content')
            await pilot.press('ctrl+u')
            await pilot.pause()
            assert tbl.cursor_row == 0
            assert 'Tool_00' in _static_text(app, '#hover-content')

            await pilot.press('escape')
            await pilot.pause()
            assert not app.is_running

    asyncio.run(_run())


def test_runtime_phase_stage_regression_trips_monotonic_hard_gate(tmp_path: Path):
    """Projection never rewrites ``stage`` labels: a later unit mis-tagged ``build``
    after ``runtime`` inside one run must trip verification-side monotonic checks."""
    db_path = tmp_path / 'state.db'
    wf_edd = 'EDD主流程-demo-1216_200000'
    with store.Store(db_path) as s:
        for idx, (uk, kind, stg, ts) in enumerate((
            ('edd:sweep_build:demo:h1:1', 'u_sweep_build_all_cpp', 'build', '2026-12-16 20:00:01'),
            ('edd:stage_pass:demo:build', 'stage_gate', 'build', '2026-12-16 20:00:05'),
            ('edd:stem_bench:demo', 'u_stem_bench_classify', 'runtime', '2026-12-16 20:00:06'),
            # Bug: later runtime-phase stem build mis-tagged under stage='build'
            ('edd:stem_build:demo', 'u_stem_build', 'build', '2026-12-16 20:00:07'),
        )):
            s.units.start(
                uk,
                workflow_id=wf_edd,
                run_id=f'r{idx + 1}',
                corpus='demo',
                stage=stg,
                kind=kind,
                started=ts,
            )
            s.units.finish(uk, status='completed', finished=ts)

    snap = projection.collect_snapshot(db_path, recent_units=20)
    tree_data = projection.build_workflow_tree_data(
        snap['recent_units'],
        active_keys=set(),
        corpora=snap['corpora'],
    )
    with pytest.raises(ValueError, match='timestamp inversion'):
        check_tree_monotonic.assert_tree_monotonic(tree_data)
    assert check_tree_monotonic.main([str(db_path)]) == 1


def test_runtime_phase_build_activities_record_runtime_stage(tmp_path: Path, monkeypatch):
    from orch import bisect_activities, edd_activities, edd_types, bisect_types

    db_path = tmp_path / 'state.db'
    with store.Store(db_path):
        pass

    log_dir = tmp_path / 'f2c_log'
    fake_ctx = SimpleNamespace(
        args=SimpleNamespace(jobs=1),
        build_curr=tmp_path / 'curr',
        cpp_candidates=tmp_path / 'cpp_candidates',
        log_dir=log_dir,
        stem_status={'sub/a.f': st.STATE_TODO},
        fflags='',
        cxxflags='',
        incr=True,
        bl_n_pass=0,
        clean=set(),
        batch_queue=[(['sub/a.f'], 1, None)],
        bisect_log_seq=0,
        bisect_log_dir=tmp_path / 'bisect_logs',
        cur_converted=set(),
    )

    monkeypatch.setattr(edd_activities, '_build_ctx', lambda **k: (fake_ctx, tmp_path, db_path, 'demo'))
    monkeypatch.setattr(edd_activities.edd_mods, 'bl_setup', lambda ctx: None)
    monkeypatch.setattr(bisect_activities, '_build_ctx', lambda **k: (fake_ctx, 'demo', db_path))
    monkeypatch.setattr(bisect_activities, '_build_mixed_only', lambda *a, **k: (True, ''))
    monkeypatch.setattr(bisect_activities, '_persist_bisect_state', lambda *a, **k: None)

    edd_activities.u_baseline_build(
        edd_types.BaselineBuildInput(
            config_path=str(tmp_path / 'cfg.json'),
            repo_root=str(tmp_path),
            db_path=str(db_path),
            corpus='demo',
            dry_run=True,
        )
    )
    edd_activities.u_stem_build(
        edd_types.StemBuildInput(
            config_path=str(tmp_path / 'cfg.json'),
            repo_root=str(tmp_path),
            db_path=str(db_path),
            corpus='demo',
            key='sub/a.f',
            stem='a',
            dry_run=True,
        )
    )
    bisect_activities.u_bisect_batch_build(
        bisect_types.BisectBatchBuildInput(
            config_path=str(tmp_path / 'cfg.json'),
            repo_root=str(tmp_path),
            db_path=str(db_path),
            corpus='demo',
            dry_run=True,
        )
    )

    with store.Store(db_path) as s:
        rows = s.conn.execute(
            "SELECT kind, stage FROM units WHERE corpus = 'demo' ORDER BY id ASC"
        ).fetchall()
    assert [(r['kind'], r['stage']) for r in rows] == [
        ('u_baseline_build', 'runtime'),
        ('u_stem_build', 'runtime'),
        ('u_bisect_batch_build', 'runtime'),
    ]


def test_projection_attaches_child_wfs_by_parent_workflow_and_exact_unit_instance(tmp_path: Path):
    db_path = tmp_path / 'state.db'
    wf1 = 'EDD主流程-demo-1216_160000'
    wf2 = 'EDD主流程-demo-1216_190000'
    fix1 = 'EDD↳提取-demo-运行失败-alpha-160000'
    fix2 = 'EDD↳提取-demo-运行失败-beta-190000'
    with store.Store(db_path) as s:
        s.conn.execute(
            """
            INSERT INTO units (
                unit_key, workflow_id, run_id, parent_workflow_id, parent_unit_key,
                corpus, stage, kind, status, outcome, started, finished, result_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                'edd:stem_bench:demo',
                wf1,
                'r1',
                '',
                '',
                'demo',
                'runtime',
                'u_stem_bench_classify',
                'completed',
                'ok',
                '2026-12-16 16:00:01',
                '2026-12-16 16:00:02',
                json.dumps({'latest_key': 'mod0.F90', 'n_pass': 0, 'n_total': 10}),
            ),
        )
        s.conn.execute(
            """
            INSERT INTO units (
                unit_key, workflow_id, run_id, parent_workflow_id, parent_unit_key,
                corpus, stage, kind, status, outcome, started, finished, result_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                'edd:stem_bench:demo',
                wf1,
                'r2',
                '',
                '',
                'demo',
                'runtime',
                'u_stem_bench_classify',
                'completed',
                'not_passed',
                '2026-12-16 16:00:10',
                '2026-12-16 16:00:11',
                json.dumps({'latest_key': 'alpha.F90', 'n_pass': 1, 'n_total': 10}),
            ),
        )
        s.conn.execute(
            """
            INSERT INTO units (
                unit_key, workflow_id, run_id, parent_workflow_id, parent_unit_key,
                corpus, stage, kind, status, outcome, started, finished, result_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                'fix:begin:demo:alpha.F90:1',
                fix1,
                'rf1',
                wf1,
                'edd:stem_bench:demo',
                'demo',
                'runtime',
                'fix_begin',
                'completed',
                'ok',
                '2026-12-16 16:00:11',
                '2026-12-16 16:00:11',
                '{}',
            ),
        )
        s.conn.execute(
            """
            INSERT INTO units (
                unit_key, workflow_id, run_id, parent_workflow_id, parent_unit_key,
                corpus, stage, kind, status, outcome, started, finished, result_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                'edd:stem_bench:demo',
                wf2,
                'r3',
                '',
                '',
                'demo',
                'runtime',
                'u_stem_bench_classify',
                'completed',
                'ok',
                '2026-12-16 19:00:01',
                '2026-12-16 19:00:02',
                json.dumps({'latest_key': 'mod0.F90', 'n_pass': 1, 'n_total': 10}),
            ),
        )
        s.conn.execute(
            """
            INSERT INTO units (
                unit_key, workflow_id, run_id, parent_workflow_id, parent_unit_key,
                corpus, stage, kind, status, outcome, started, finished, result_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                'edd:stem_bench:demo',
                wf2,
                'r4',
                '',
                '',
                'demo',
                'runtime',
                'u_stem_bench_classify',
                'completed',
                'not_passed',
                '2026-12-16 19:00:10',
                '2026-12-16 19:00:11',
                json.dumps({'latest_key': 'beta.F90', 'n_pass': 1, 'n_total': 10}),
            ),
        )
        s.conn.execute(
            """
            INSERT INTO units (
                unit_key, workflow_id, run_id, parent_workflow_id, parent_unit_key,
                corpus, stage, kind, status, outcome, started, finished, result_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                'fix:begin:demo:beta.F90:1',
                fix2,
                'rf2',
                wf2,
                'edd:stem_bench:demo',
                'demo',
                'runtime',
                'fix_begin',
                'completed',
                'ok',
                '2026-12-16 19:00:11',
                '2026-12-16 19:00:11',
                '{}',
            ),
        )
        s.conn.commit()

    snap = projection.collect_snapshot(db_path, recent_units=20)
    tree = projection.build_workflow_tree_data(
        snap['recent_units'],
        active_keys=set(),
        corpora=snap['corpora'],
    )
    assert [st_grp['stage'] for st_grp in tree[0]['stages']] == ['runtime', 'runtime']
    runtime_wfs = [
        wf_node
        for st_grp in tree[0]['stages']
        for wf_node in st_grp['workflows']
    ]
    assert [w['workflow_id'] for w in runtime_wfs] == [wf1, wf2]
    by_wf = {w['workflow_id']: w for w in runtime_wfs}

    wf1_units = [e for e in by_wf[wf1]['entries'] if e['type'] == 'unit']
    assert wf1_units[0]['unit']['outcome'] == 'ok'
    assert wf1_units[0]['children'] == []
    assert wf1_units[1]['unit']['outcome'] == 'not_passed'
    assert [c['workflow_id'] for c in wf1_units[1]['children']] == [fix1]

    wf2_units = [e for e in by_wf[wf2]['entries'] if e['type'] == 'unit']
    assert wf2_units[0]['unit']['outcome'] == 'ok'
    assert wf2_units[0]['children'] == []
    assert wf2_units[1]['unit']['outcome'] == 'not_passed'
    assert [c['workflow_id'] for c in wf2_units[1]['children']] == [fix2]


def test_workflow_tree_resumed_runs_and_concurrent_signals_are_strictly_monotonic(tmp_path: Path):
    from orch.cli import _record_control_signal

    db_path = tmp_path / 'state.db'
    wf1 = 'EDD主流程-demo-1216_163413'
    wf2 = 'EDD主流程-demo-续跑-1216_194933'
    fix1 = 'EDD↳提取-demo-转换失败-a-第1轮-163413'
    tdd1 = 'EDD↳提取↳TDD-demo-gap_a-第1轮-163413'

    def _ins(s: store.Store, row: tuple[str, ...]) -> None:
        uk, wid, pwid, puk, stg, kind, status, outcome, started, finished = row
        s.conn.execute(
            """
            INSERT INTO units (
                unit_key, workflow_id, run_id, parent_workflow_id, parent_unit_key,
                corpus, stage, kind, status, outcome, started, finished, result_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (uk, wid, f'r-{uk}', pwid, puk, 'demo', stg, kind, status, outcome, started, finished, '{}'),
        )

    with store.Store(db_path) as s:
        for row in (
            ('wf:enter:1', wf1, '', '', 'setup', 'wf_enter', 'completed', 'ok', '2026-12-16 16:34:13', '2026-12-16 16:34:13'),
            ('edd:convert:demo:h1', wf1, '', '', 'convert', 'u_convert_candidates', 'completed', 'ok', '2026-12-16 16:34:14', '2026-12-16 16:35:00'),
            ('fix:begin:demo:a.F90:1', fix1, wf1, 'edd:convert:demo:h1', 'convert', 'fix_begin', 'completed', 'ok', '2026-12-16 16:35:01', '2026-12-16 16:35:01'),
            ('tdd:fix:gap_a:1', tdd1, fix1, '', 'convert', 'tdd_agent_fix', 'running', '', '2026-12-16 16:35:02', ''),
        ):
            _ins(s, row)
        s.conn.commit()

    # Sending stop to parent wf1 while grandchild tdd1 is running attaches control_signal to tdd1.
    _record_control_signal(db_path, wf1, action='stop', reason='pause')

    with store.Store(db_path) as s:
        ctrl = s.conn.execute(
            "SELECT workflow_id, parent_workflow_id, result_json FROM units WHERE kind = 'control_signal'"
        ).fetchone()
        assert ctrl is not None
        assert ctrl['workflow_id'] == tdd1
        assert ctrl['parent_workflow_id'] == fix1
        assert json.loads(ctrl['result_json'])['target'] == wf1

        # Back-date control_signal inside tdd1's window so DB id ASC matches realistic timing.
        s.conn.execute(
            "UPDATE units SET started = '2026-12-16 16:36:10', finished = '2026-12-16 16:36:10' WHERE kind = 'control_signal'"
        )
        s.conn.execute(
            "UPDATE units SET status = 'completed', outcome = 'ok', finished = '2026-12-16 16:38:00' WHERE unit_key = 'tdd:fix:gap_a:1'"
        )
        for row in (
            ('tdd:commit:gap_a:1', tdd1, fix1, '', 'convert', 'tdd_commit_src', 'completed', 'ok', '2026-12-16 16:38:01', '2026-12-16 16:38:02'),
            ('edd:sweep_build:demo:h2:1', wf1, '', '', 'build', 'u_sweep_build_all_cpp', 'completed', 'ok', '2026-12-16 16:40:10', '2026-12-16 16:40:20'),
            ('edd:stem_bench:demo', wf1, '', '', 'runtime', 'u_stem_bench_classify', 'completed', 'ok', '2026-12-16 18:31:40', '2026-12-16 18:31:42'),
            # Resumed run repeats setup -> convert -> build -> runtime after wf1 runtime
            ('wf:enter:2', wf2, '', '', 'setup', 'wf_enter', 'completed', 'ok', '2026-12-16 19:49:34', '2026-12-16 19:49:34'),
            ('edd:stage_pass:demo:convert', wf2, '', '', 'convert', 'stage_gate', 'completed', 'ok', '2026-12-16 19:49:35', '2026-12-16 19:49:35'),
            ('edd:sweep_build:demo:h2:2', wf2, '', '', 'build', 'u_sweep_build_all_cpp', 'completed', 'ok', '2026-12-16 19:49:36', '2026-12-16 19:49:49'),
            ('edd:stem_build:demo', wf2, '', '', 'runtime', 'u_stem_build', 'completed', 'ok', '2026-12-16 19:49:50', '2026-12-16 19:49:52'),
        ):
            _ins(s, row)
        s.conn.commit()

    snap = projection.collect_snapshot(db_path, recent_units=50)
    tree_data = projection.build_workflow_tree_data(
        snap['recent_units'], active_keys=set(), corpora=snap['corpora'],
    )
    check_tree_monotonic.assert_tree_monotonic(tree_data)
    assert [st_grp['stage'] for st_grp in tree_data[0]['stages']] == [
        'setup', 'convert', 'build', 'runtime',
        'setup', 'convert', 'build', 'runtime',
    ]

    tree_widget: Tree = Tree('')
    watch._populate_workflow_tree(tree_widget, snap, lang='zh')
    check_tree_monotonic.assert_rendered_tree_monotonic(tree_widget)
    assert check_tree_monotonic.check_db(db_path) == []
    assert check_tree_monotonic.main([str(db_path)]) == 0
    stage_keys = [
        node.data['_node_key']
        for node in tree_widget.root.children[0].children
        if isinstance(node.data, dict) and node.data.get('kind') == 'stage'
    ]
    assert len(stage_keys) == 8
    assert len(set(stage_keys)) == 8


def test_monotonic_hard_gate_catches_parent_signal_and_out_of_order_timestamps(tmp_path: Path):
    """Production watch/projection render faithfully without crashing or hiding anomalies;
    verification-side check_tree_monotonic rejects parent-signal and out-of-order bugs."""
    db_parent = tmp_path / 'parent_sig.db'
    wf1 = 'EDD主流程-demo-1216_163413'
    fix1 = 'EDD↳提取-demo-转换失败-a-第1轮-163413'
    tdd1 = 'EDD↳提取↳TDD-demo-gap_a-第1轮-163413'
    with store.Store(db_parent) as s:
        for uk, wid, pwid, puk, kind, started, finished in (
            ('edd:convert:demo:h1', wf1, '', '', 'u_convert_candidates', '2026-12-16 16:34:14', '2026-12-16 16:35:00'),
            ('fix:begin:demo:a.F90:1', fix1, wf1, 'edd:convert:demo:h1', 'fix_begin', '2026-12-16 16:35:01', '2026-12-16 16:35:01'),
            ('tdd:fix:gap_a:1', tdd1, fix1, '', 'tdd_agent_fix', '2026-12-16 16:35:02', '2026-12-16 16:38:00'),
            # Pre-fix bug: concurrent control_signal recorded on blocked parent wf1
            (f'control:stop:{wf1}:1', wf1, '', '', 'control_signal', '2026-12-16 16:36:10', '2026-12-16 16:36:10'),
            ('tdd:commit:gap_a:1', tdd1, fix1, '', 'tdd_commit_src', '2026-12-16 16:38:01', '2026-12-16 16:38:02'),
        ):
            s.conn.execute(
                """
                INSERT INTO units (
                    unit_key, workflow_id, run_id, parent_workflow_id, parent_unit_key,
                    corpus, stage, kind, status, outcome, started, finished, result_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (uk, wid, f'r-{uk}', pwid, puk, 'demo', 'convert', kind, 'completed', 'ok', started, finished, '{}'),
            )
        s.conn.commit()

    snap_parent = projection.collect_snapshot(db_parent, recent_units=20)
    parent_tree_data = projection.build_workflow_tree_data(
        snap_parent['recent_units'], active_keys=set(), corpora=snap_parent['corpora'],
    )
    with pytest.raises(ValueError, match='timestamp inversion'):
        check_tree_monotonic.assert_tree_monotonic(parent_tree_data)
    parent_tree: Tree = Tree('')
    watch._populate_workflow_tree(parent_tree, snap_parent, lang='zh')
    with pytest.raises(ValueError, match='timestamp inversion'):
        check_tree_monotonic.assert_rendered_tree_monotonic(parent_tree)

    # Later DB id with earlier started timestamp must not be hidden by timestamp sorting.
    db_ooo = tmp_path / 'ooo.db'
    with store.Store(db_ooo) as s:
        s.units.start(
            'tdd:fix:gap_a:1',
            workflow_id='TDD主流程-demo-1',
            corpus='demo',
            stage='convert',
            kind='tdd_agent_fix',
            started='2026-12-16 16:40:00',
        )
        s.units.finish('tdd:fix:gap_a:1', status='completed', finished='2026-12-16 16:40:01')
        s.units.start(
            'tdd:commit:gap_a:1',
            workflow_id='TDD主流程-demo-1',
            corpus='demo',
            stage='convert',
            kind='tdd_commit_src',
            started='2026-12-16 16:39:00',
        )
        s.units.finish('tdd:commit:gap_a:1', status='completed', finished='2026-12-16 16:39:01')

    snap_ooo = projection.collect_snapshot(db_ooo, recent_units=20)
    ooo_tree_data = projection.build_workflow_tree_data(
        snap_ooo['recent_units'], active_keys=set(), corpora=snap_ooo['corpora'],
    )
    with pytest.raises(ValueError, match='timestamp inversion'):
        check_tree_monotonic.assert_tree_monotonic(ooo_tree_data)

    tree_widget: Tree = Tree('')
    watch._populate_workflow_tree(tree_widget, snap_ooo, lang='zh')
    # Live watch renders DB truth without injecting artificial warning banners or crashing.
    assert '时间单调性校验失败' not in _textual_tree_text(tree_widget)
    with pytest.raises(ValueError, match='timestamp inversion'):
        check_tree_monotonic.assert_rendered_tree_monotonic(tree_widget)
    assert check_tree_monotonic.main([str(db_ooo)]) == 1


def test_rendered_tree_monotonic_hard_gate_rejects_inversion():
    tree_widget: Tree = Tree('')
    tree_widget.root.add_leaf(
        'later-unit',
        data={
            '_node_key': 'unit:1',
            'kind': 'unit',
            'data': {'unit_key': 'u:later', 'started': '2026-12-16 20:00:00', 'finished': '2026-12-16 20:00:01'},
        },
    )
    tree_widget.root.add_leaf(
        'earlier-unit',
        data={
            '_node_key': 'unit:2',
            'kind': 'unit',
            'data': {'unit_key': 'u:earlier', 'started': '2026-12-16 19:00:00', 'finished': '2026-12-16 19:00:01'},
        },
    )
    with pytest.raises(ValueError, match='timestamp inversion'):
        check_tree_monotonic.assert_rendered_tree_monotonic(tree_widget)


def test_leaf_becoming_branch_stays_expanded_while_user_collapsed_branch_stays_collapsed(tmp_path):
    """Leaves never get recorded as user-collapsed when they later gain children."""
    db_path = tmp_path / 'leaf_to_branch.db'
    with store.Store(db_path) as s:
        s.units.start(
            'edd:sweep_build:demo:h:1',
            workflow_id='EDD主流程-demo-续跑-1217_092754',
            corpus='demo',
            stage='build',
            kind='u_sweep_build_all_cpp',
            started='2026-12-17 09:28:00',
        )
        s.units.finish('edd:sweep_build:demo:h:1', status='failed', finished='2026-12-17 09:28:10')

    tree_widget: Tree = Tree('')
    snap1 = projection.collect_snapshot(db_path, recent_units=20)
    watch._populate_workflow_tree(tree_widget, snap1, lang='zh')

    collapsed_before: set[str] = set()
    watch._collect_collapsed_keys(tree_widget.root, collapsed_before)
    assert collapsed_before == set()

    # Now add a child extract workflow attached to that unit (like a 2nd tick refresh).
    with store.Store(db_path) as s:
        s.units.start(
            'fix:et_agent:demo:a.f90:1:1',
            workflow_id='EDD↳提取-demo-编译失败-基线失败-第1轮-092754',
            parent_workflow_id='EDD主流程-demo-续跑-1217_092754',
            parent_unit_key='edd:sweep_build:demo:h:1',
            corpus='demo',
            stage='build',
            kind='et_agent',
            started='2026-12-17 09:28:11',
        )

    snap2 = projection.collect_snapshot(db_path, recent_units=20)
    watch._populate_workflow_tree(tree_widget, snap2, lang='zh')
    sweep_node = watch._find_node_by_key(tree_widget.root, 'unit:1')
    assert sweep_node is not None
    assert sweep_node.children
    assert sweep_node.is_expanded is True

    # Explicitly collapsing a branch must still be preserved across refresh.
    sweep_node.collapse()
    snap3 = projection.collect_snapshot(db_path, recent_units=20)
    watch._populate_workflow_tree(tree_widget, snap3, lang='zh')
    sweep_node_after = watch._find_node_by_key(tree_widget.root, 'unit:1')
    assert sweep_node_after is not None
    assert sweep_node_after.is_expanded is False


def test_watch_overview_dependency_layers_matches_progress_graph_and_hover(tmp_path: Path):
    target_dir = tmp_path / 'build_demo'
    target_dir.mkdir()
    graph = {
        'total': 5,
        'mode': 'target',
        'layers': [
            ['app/main.f90', 'test/main.f90'],
            ['src/mod_a.f90', 'src/mod_b.f90', 'src/extra_unscoped.f90'],
        ],
    }
    (target_dir / 'progress_graph.json').write_text(json.dumps(graph), encoding='utf-8')

    db_path = tmp_path / 'ov.db'
    with store.Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(target_dir))
        s.stems.replace_all(
            'demo',
            {
                'app/main.f90': 'PASS',
                'test/main.f90': 'CRASHED',
                'src/mod_a.f90': 'BUILD_FAIL',
                'src/mod_b.f90': 'F2C_FAIL',
                store.BASELINE_KEY: 'PASS',
            },
        )

    async def _run() -> None:
        app = watch.AlforceWatchApp(db_path, interval=60.0)
        async with app.run_test(size=(140, 36)) as pilot:
            await pilot.pause()
            assert app._active_tab_id() == 'tab-page'
            corp_txt = _static_text(app, '#overview-corpus')
            assert '未处理' not in corp_txt
            assert '通过F2C转换 3' in corp_txt
            assert '通过cpp构建 2' in corp_txt
            assert '通过运行测试 1' in corp_txt
            assert '共 5' in corp_txt
            assert '依赖层 (消费者 -> 生产者)' in corp_txt

            ov = app.query_one('#overview-tree', Tree)
            c_node = ov.root.children[0]
            assert c_node.is_expanded is False
            c_node.expand()
            await pilot.pause()
            tree_txt = _textual_tree_text(ov)
            assert 'L0 (2 文件, 1/2 运行通过)' in tree_txt
            assert 'L1 (3 文件, 0/3 运行通过)' in tree_txt
            assert '■' in tree_txt

            l0_node = c_node.children[0]
            assert l0_node.is_expanded is False
            ov.move_cursor(l0_node, animate=False)
            await pilot.pause()
            hover_l0 = _static_text(app, '#hover-content')
            assert 'L0 (消费者 -> 生产者)' in hover_l0
            assert 'app/main.f90 [通过运行测试] (PASS)' in hover_l0
            assert 'test/main.f90 [通过cpp构建] (CRASHED)' in hover_l0

            l0_node.expand()
            await pilot.pause()
            app.refresh_snapshot()
            await pilot.pause()
            c_after = watch._find_node_by_key(ov.root, 'ov:corpus:demo')
            assert c_after is not None and c_after.is_expanded is True
            l0_after = watch._find_node_by_key(ov.root, 'ov:layer:demo:0')
            assert l0_after is not None
            assert l0_after.is_expanded is True

            await pilot.press('l')
            await pilot.pause()
            corp_en = _static_text(app, '#overview-corpus')
            assert 'Dependency layers (consumer -> producer)' in corp_en
            assert 'unprocessed' not in corp_en
            assert 'f2c 3  cpp built 2  tested 1  total 5' in corp_en
            import re
            hover_en = _static_text(app, '#hover-content')
            assert not re.search(r'[\u4e00-\u9fff]', corp_en)
            assert not re.search(r'[\u4e00-\u9fff]', hover_en)
            await pilot.press('q')

    asyncio.run(_run())


def test_watch_tab1_has_no_live_progress_pane(tmp_path: Path):
    db_path = tmp_path / 'no_prog_tab1.db'
    with store.Store(db_path) as s:
        s.units.start(
            'edd:convert:demo',
            workflow_id='EDD主流程-demo-1217_120000',
            corpus='demo',
            stage='convert',
            kind='convert',
            started='2026-12-17 12:00:01',
        )

    async def _run() -> None:
        app = watch.AlforceWatchApp(db_path, interval=60.0)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            footer_zh = _static_text(app, '#footer-bar')
            assert 'p:实时进度' not in footer_zh

            await pilot.press('2')
            await pilot.pause()
            assert app._active_tab_id() == 'tab-units'
            assert list(app.query('#units-progress-pane')) == []
            assert list(app.query('#units-progress')) == []

            await pilot.press('l')
            await pilot.pause()
            assert 'p:Progress' not in _static_text(app, '#footer-bar')
            await pilot.press('q')

    asyncio.run(_run())


def test_resumed_convert_gate_preserves_existing_build_gate_and_dep_states(tmp_path: Path):
    """Resumed runs re-emit stage_gate(convert) after stage_gate(build); build stays green."""
    target_dir = tmp_path / 'build_resumed'
    target_dir.mkdir()
    (target_dir / 'progress_graph.json').write_text(
        json.dumps({'total': 3, 'mode': 'target', 'layers': [['a.f90'], ['b.f90', 'c.f90']]}),
        encoding='utf-8',
    )
    db_path = tmp_path / 'resumed.db'
    with store.Store(db_path) as s:
        s.corpus.ensure('resumed', target_dir=str(target_dir))
        s.stems.replace_all(
            'resumed',
            {'a.f90': 'PASS', 'b.f90': 'TODO', 'c.f90': 'TODO', store.BASELINE_KEY: 'PASS'},
        )
        e1 = s.units.start('edd:convert:resumed', corpus='resumed', stage='convert', kind='u_convert_candidates')
        s.units.finish('edd:convert:resumed', exec_id=e1, result={'ok': True})
        e2 = s.units.start('edd:sweep_build:resumed', corpus='resumed', stage='build', kind='u_sweep_build_all_cpp')
        s.units.finish('edd:sweep_build:resumed', exec_id=e2, result={'build_ok': True, 'n_stems': 3})
        e3 = s.units.start('edd:stage_pass:build:resumed', corpus='resumed', stage='build', kind='stage_gate')
        s.units.finish('edd:stage_pass:build:resumed', exec_id=e3, result={'passed': True, 'n_total': 3})
        # Simulate resumed run emitting stage_gate(convert) without a new u_convert_candidates.
        e4 = s.units.start('edd:stage_pass:convert:resumed', corpus='resumed', stage='convert', kind='stage_gate')
        s.units.finish('edd:stage_pass:convert:resumed', exec_id=e4, result={'passed': True, 'n_total': 3})

    snap = projection.collect_snapshot(db_path)
    corp = snap['corpora']['resumed']
    assert corp['progress'] == {'convert': 3, 'build': 3, 'runtime': 1}
    dep = corp['dependency_layers']
    assert 'unprocessed' not in dep
    assert dep['tested'] == 1
    assert dep['built'] == 3
    assert dep['converted'] == 3


def test_overview_layer_squares_wrap_into_multiple_rows(tmp_path: Path):
    """Layers with many stems wrap colored squares across multiple rows fitting the tree width."""
    target_dir = tmp_path / 'build_many'
    target_dir.mkdir()
    l0_stems = [f'src/mod_{i:03d}.f90' for i in range(120)]
    l1_stems = ['app/a.f90', 'app/b.f90', 'app/c.f90']
    (target_dir / 'progress_graph.json').write_text(
        json.dumps({
            'total': len(l0_stems) + len(l1_stems),
            'mode': 'target',
            'layers': [l0_stems, l1_stems],
        }),
        encoding='utf-8',
    )
    stem_map = {store.BASELINE_KEY: 'PASS'}
    for i, sname in enumerate(l0_stems):
        if i < 30:
            stem_map[sname] = 'PASS'
        elif i < 60:
            stem_map[sname] = 'WIP'
        elif i < 90:
            stem_map[sname] = 'BUILD_FAIL'
        else:
            stem_map[sname] = 'TODO'
    for sname in l1_stems:
        stem_map[sname] = 'TODO'

    db_path = tmp_path / 'many.db'
    with store.Store(db_path) as s:
        s.corpus.ensure('many', target_dir=str(target_dir))
        s.stems.replace_all('many', stem_map)
        e1 = s.units.start('edd:convert:many', corpus='many', stage='convert', kind='u_convert_candidates')
        s.units.finish('edd:convert:many', exec_id=e1, result={'ok': True})

    def _row_nodes(root, layer_idx: int):
        prefix = f'ov:layer:many:{layer_idx}:row:'
        found = []

        def _walk(node):
            data = node.data if isinstance(node.data, dict) else {}
            key = str(data.get('_node_key') or '')
            if key.startswith(prefix):
                found.append(node)
            for ch in node.children:
                _walk(ch)

        _walk(root)
        return found

    async def _run() -> None:
        app = watch.AlforceWatchApp(db_path, interval=60.0)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await pilot.pause()
            ov = app.query_one('#overview-tree', Tree)
            assert ov.root.children[0].is_expanded is False
            ov.root.children[0].expand()
            await pilot.pause()
            rows_l0 = _row_nodes(ov.root, 0)
            rows_l1 = _row_nodes(ov.root, 1)

            # Large layer (120 stems) wraps into multiple rows; small sibling layer (3 stems) stays inline.
            assert len(rows_l0) > 1
            assert rows_l1 == []
            assert sum(r.label.plain.count('■') for r in rows_l0) == 120
            tree_w = max(int(ov.scrollable_content_region.width), int(ov.size.width))
            assert all(r.label.cell_len <= tree_w for r in rows_l0)

            l0_node = watch._find_node_by_key(ov.root, 'ov:layer:many:0')
            l1_node = watch._find_node_by_key(ov.root, 'ov:layer:many:1')
            assert l0_node is not None and '■' not in l0_node.label.plain
            assert l1_node is not None and l1_node.label.plain.count('■') == 3

            # Selecting a wrapped square row still shows the layer details in hover-pane.
            ov.move_cursor(rows_l0[0], animate=False)
            await pilot.pause()
            hover_txt = _static_text(app, '#hover-content')
            assert 'L0 (消费者 -> 生产者)' in hover_txt

            # Hiding hover-pane widens the tree and re-wraps into fewer rows.
            narrow_rows = len(rows_l0)
            await pilot.press('i')
            await pilot.pause()
            await pilot.pause()
            rows_wide = _row_nodes(ov.root, 0)
            assert 1 <= len(rows_wide) < narrow_rows
            assert sum(r.label.plain.count('■') for r in rows_wide) == 120
            await pilot.press('q')

    asyncio.run(_run())


def test_stop_requested_clears_after_workflow_exit_paused(tmp_path):
    """A clean pause (workflow.exit with status='paused') clears stop_requested."""
    from edd.projection import collect_snapshot
    from edd.store import Store

    db_path = tmp_path / 'state.db'
    wf_id = 'EDD主流程-demo-续跑-1218_202720'
    with Store(db_path) as s:
        s.events.emit(
            'stop.requested',
            {'reason': 'clean pause', 'target': wf_id, 'action': 'stop'},
            workflow_id=wf_id,
            unit_key=f'control:stop:{wf_id}:1',
        )

    snap_before = collect_snapshot(db_path)
    assert snap_before['stop_requested'] is not None
    assert snap_before['stop_requested']['workflow_id'] == wf_id

    with Store(db_path) as s:
        s.events.emit(
            'workflow.exit',
            {'workflow_type': 'edd', 'corpus': 'demo', 'status': 'paused', 'exit_code': 76},
            workflow_id=wf_id,
            unit_key=f'wf:exit:{wf_id}:run1',
        )

    snap_after = collect_snapshot(db_path)
    assert snap_after['stop_requested'] is None


def test_watch_renders_codereview_agent_usage_and_verdict():
    from edd import projection

    assert watch._unit_category_meta('tdd:codereview:gap_x:1:h', 'tdd_code_review', 'zh') == (
        'Agent审查',
        'bold bright_magenta',
    )
    assert watch._format_unit_action('tdd:codereview:gap_x:1:h', 'tdd_code_review', {}, 'zh') == '代码审查 gap_x'

    codex_usage = projection._parse_usage_record({
        'id': 1,
        'ts': '2026-12-19 19:26:55',
        'workflow_id': 'wf',
        'run_id': 'r1',
        'unit_key': 'tdd:codereview:gap_x:1:h',
        'data_json': json.dumps({
            'backend': 'codex',
            'usage': {
                'input_tokens': 1000,
                'cached_input_tokens': 800,
                'cache_write_input_tokens': 50,
                'output_tokens': 200,
            },
        }),
    })
    assert codex_usage is not None
    assert codex_usage['cache_read_input_tokens'] == 800
    assert codex_usage['cache_creation_input_tokens'] == 50

    agy_usage = projection._parse_usage_record({
        'id': 2,
        'ts': '2026-12-19 19:25:39',
        'workflow_id': 'wf',
        'run_id': 'r1',
        'unit_key': 'tdd:fix:gap_x:2',
        'data_json': json.dumps({
            'backend': 'agy',
            'usage': {
                'input_tokens': 500,
                'cache_read_tokens': 300,
                'output_tokens': 100,
            },
        }),
    })
    assert agy_usage is not None
    assert agy_usage['cache_read_input_tokens'] == 300

    # New review units carry explicit profile name in result.agent; legacy rows fall back to agent_usage.backend.
    row_profile = {
        'unit_key': 'tdd:codereview:gap_x:2:h',
        'kind': 'tdd_code_review',
        'status': 'completed',
        'outcome': 'ok',
        'attempt': 2,
        'tool_calls_count': 10,
        'agent_usage': codex_usage,
        'result': {
            'agent': 'codex-astra-6.3-medium',
            'verdict': 'reject',
            'summary': 'found ABI issue',
            'blocking_issues': ['abi_mangle.h:87'],
        },
    }
    txt_profile = watch._build_hover_text({'kind': 'unit', 'data': row_profile}, lang='zh').plain
    assert 'Agent: codex-astra-6.3-medium' in txt_profile
    assert '工具调用: 10' in txt_profile
    assert 'cache=800' in txt_profile
    assert '审查结论: reject' in txt_profile
    assert '摘要: found ABI issue' in txt_profile

    row_legacy = dict(row_profile)
    row_legacy['result'] = {'verdict': 'approve', 'summary': 'ok'}
    txt_legacy = watch._build_hover_text({'kind': 'unit', 'data': row_legacy}, lang='zh').plain
    assert 'Agent: codex' in txt_legacy
    assert '审查结论: approve' in txt_legacy


def test_agent_meta_hydrates_watch_unit_tool_call_and_usage(tmp_path):
    db_path = tmp_path / 'agent_meta.db'
    wf_id = 'wf-meta-1'
    ukey = 'tdd:codereview:gap_x:1:h'
    meta = {
        'profile': 'codex-astra-6.3-medium',
        'client': 'codex',
        'model': 'gpt-6.3-astra',
        'effort': 'medium',
    }
    with store.Store(db_path) as s:
        s.units.start(ukey, workflow_id=wf_id, run_id='r1', kind='tdd_code_review', attempt=1)
        sink = events.EventSink(store=s, workflow_id=wf_id, run_id='r1', unit_key=ukey)
        sink.emit('agent.meta', dict(meta))
        cb = events.make_agent_event_cb(sink, agent_meta=meta)
        cb(StreamEvent(
            kind='tool_call',
            backend='codex',
            tool_name='exec_command',
            tool_call_id='call_1',
            tool_input={'cmd': 'git diff'},
        ))
        cb(StreamEvent(
            kind='usage',
            backend='codex',
            usage={'input_tokens': 1200, 'cached_input_tokens': 400, 'output_tokens': 150},
        ))

    snap = projection.collect_snapshot(db_path)
    assert snap['active_units'][0]['agent_meta'] == meta
    assert snap['recent_tool_calls'][0]['client'] == 'codex'
    assert snap['recent_tool_calls'][0]['model'] == 'gpt-6.3-astra'
    assert snap['recent_tool_calls'][0]['effort'] == 'medium'
    assert snap['latest_agent_usage']['client'] == 'codex'
    assert snap['latest_agent_usage']['model'] == 'gpt-6.3-astra'
    assert snap['latest_agent_usage']['effort'] == 'medium'

    unit_hover = watch._build_hover_text({'kind': 'unit', 'data': snap['active_units'][0]}, lang='zh').plain
    assert 'Agent: codex (codex-astra-6.3-medium)' in unit_hover
    assert '模型: gpt-6.3-astra' in unit_hover
    assert 'Effort: medium' in unit_hover

    tc_hover = watch._build_hover_text({'kind': 'tool_call', 'data': snap['recent_tool_calls'][0]}, lang='zh').plain
    assert '客户端: codex (codex-astra-6.3-medium)' in tc_hover
    assert '模型: gpt-6.3-astra' in tc_hover
    assert 'Effort: medium' in tc_hover

    usage_txt = watch._usage_text(snap['latest_agent_usage'], 'zh')
    assert 'codex (gpt-6.3-astra/medium)' in usage_txt

    trace_res = supervisor_api.get_agent_trace(tmp_path, db_path=db_path, unit_key=ukey)
    assert trace_res['agent_meta'] == meta
    assert trace_res['tool_calls'][0]['client'] == 'codex'
    assert trace_res['tool_calls'][0]['model'] == 'gpt-6.3-astra'
    assert trace_res['tool_calls'][0]['effort'] == 'medium'

    usage_res = supervisor_api.get_agent_usage(tmp_path, db_path=db_path)
    assert usage_res['latest']['client'] == 'codex'
    assert usage_res['records'][0]['client'] == 'codex'
    assert usage_res['records'][0]['model'] == 'gpt-6.3-astra'
    assert usage_res['records'][0]['effort'] == 'medium'


def test_unit_events_do_not_bleed_across_workflows_reusing_unit_key(tmp_path):
    db_path = tmp_path / 'wf_scope.db'
    ukey = 'tdd:fix:gap_shared:1'
    meta_old = {'profile': 'old', 'client': 'claude', 'model': 'opus', 'effort': 'low'}
    meta_new = {'profile': 'agy', 'client': 'agy', 'model': 'gemini-helium', 'effort': 'high'}

    with store.Store(db_path) as s:
        s.units.start(ukey, workflow_id='wf-1', run_id='r1', kind='tdd_agent_fix', attempt=1)
        sink1 = events.EventSink(store=s, workflow_id='wf-1', run_id='r1', unit_key=ukey)
        sink1.emit('agent.meta', dict(meta_old))
        events.make_heartbeat_cb(sink1)(HeartbeatInfo(
            elapsed_s=10.0, last_tool_call='edit_file', output_lines=5, output_bytes=100, tool_calls=7,
        ))
        cb1 = events.make_agent_event_cb(sink1, agent_meta=meta_old)
        cb1(StreamEvent(kind='tool_call', backend='claude', tool_name='edit_file', tool_call_id='c1', tool_input={}))
        cb1(StreamEvent(kind='usage', backend='claude', usage={'input_tokens': 999, 'output_tokens': 11}))
        s.units.finish(ukey, status='paused', outcome='paused', workflow_id='wf-1')

        # Second workflow starts same unit_key BEFORE any tool_call or usage occurs.
        s.units.start(ukey, workflow_id='wf-2', run_id='r2', kind='tdd_agent_fix', attempt=1)
        sink2 = events.EventSink(store=s, workflow_id='wf-2', run_id='r2', unit_key=ukey)
        sink2.emit('agent.meta', dict(meta_new))

    snap = projection.collect_snapshot(db_path)
    assert len(snap['active_units']) == 1
    active = snap['active_units'][0]
    assert active['workflow_id'] == 'wf-2'
    assert active['agent_meta'] == meta_new
    assert active['tool_calls_count'] == 0
    assert 'heartbeat' not in active
    assert 'agent_usage' not in active

    trace_default = supervisor_api.get_agent_trace(tmp_path, db_path=db_path)
    assert trace_default['workflow_id'] == 'wf-2'
    assert trace_default['agent_meta'] == meta_new
    assert trace_default['heartbeat'] is None
    assert trace_default['tool_calls'] == []

    trace_wf1 = supervisor_api.get_agent_trace(tmp_path, db_path=db_path, unit_key=ukey, workflow_id='wf-1')
    assert trace_wf1['agent_meta'] == meta_old
    assert trace_wf1['count'] == 1
    assert trace_wf1['heartbeat']['tool_calls'] == 7


def test_generic_intra_workflow_parent_unit_key_tree(tmp_path):
    """Generic intra-workflow parent_unit_key nests units without bisect logic."""
    from util import check_tree_monotonic

    db_path = tmp_path / 'intra_wf.db'
    wf = 'EDD主流程-demo-1226_030000'
    with store.Store(db_path) as s:
        for ukey, puk, kind, st_ts, fin_ts, dur_ms in (
            ('demo:step:a', '', 'step_a', '2026-12-26 03:00:00', '2026-12-26 03:00:10', 1000),
            ('demo:step:b', 'demo:step:a', 'step_b', '2026-12-26 03:00:01', '2026-12-26 03:00:05', 2000),
            ('demo:step:c', 'demo:step:b', 'step_c', '2026-12-26 03:00:02', '2026-12-26 03:00:04', 3000),
            ('demo:step:d', 'demo:step:a', 'step_d', '2026-12-26 03:00:06', '2026-12-26 03:00:09', 4000),
        ):
            s.units.start(
                ukey,
                workflow_id=wf,
                parent_unit_key=puk,
                corpus='demo',
                stage='runtime',
                kind=kind,
                started=st_ts,
            )
            s.units.finish(
                ukey,
                status='completed',
                outcome='ok',
                result={'duration_ms': dur_ms},
                finished=fin_ts,
            )

    snap = projection.collect_snapshot(db_path, recent_units=50)
    tree = projection.build_workflow_tree_data(
        snap['recent_units'], active_keys=set(), corpora=snap.get('corpora'),
    )
    assert len(tree) == 1
    wf_node = tree[0]['stages'][0]['workflows'][0]
    assert len(wf_node['entries']) == 1
    a = wf_node['entries'][0]
    assert a['unit']['unit_key'] == 'demo:step:a'
    assert [e['unit']['unit_key'] for e in a['entries']] == ['demo:step:b', 'demo:step:d']
    assert [e['unit']['unit_key'] for e in a['entries'][0]['entries']] == ['demo:step:c']
    # Workflow stats include every nested unit (no dropped children).
    assert wf_node['stats']['unit_count'] == 4
    check_tree_monotonic.assert_tree_monotonic(tree)


def test_bisect_native_db_tree_render_collapse_and_hover(tmp_path):
    """DB-native bisect units render slice/depth labels, collapse PASS leaves, keep toggles, and pass monotonicity."""
    from typing import Any
    from textual.widgets import Tree
    from util import check_tree_monotonic

    db_path = tmp_path / 'bisect_native.db'
    wf = 'EDD↳二分-demo-030000'
    fix_wf = 'EDD↳提取-demo-二分定位-f04-第1轮-030000'
    parent_edd = 'EDD主流程-demo-1226_030000'

    def _add_batch(
        s,
        seq: int,
        *,
        parent_uk: str,
        stems: list[str],
        lo: int,
        hi: int,
        total: int,
        depth: int,
        layer: int = 0,
        is_retest: bool = False,
        outcome: str = 'PASS',
        ts_base: int,
        running_only: bool = False,
    ) -> tuple[str, str]:
        build_uk = f'bisect:batch_build:demo:{seq}:h1'
        bench_uk = f'bisect:batch_bench:demo:{seq}:h1'
        st = f'2026-12-26 03:{ts_base // 60:02d}:{ts_base % 60:02d}'
        fin = f'2026-12-26 03:{(ts_base + 2) // 60:02d}:{(ts_base + 2) % 60:02d}'
        meta = {
            'cur_seq': seq,
            'cur_layer': layer,
            'layer_total': total,
            'slice_start': lo,
            'slice_end': hi,
            'split_depth': depth,
            'is_retest': is_retest,
            'batch': stems,
            'cur_parent': None if not parent_uk else int(parent_uk.split(':')[3]),
        }
        s.units.start(
            build_uk, workflow_id=wf, parent_workflow_id=parent_edd,
            parent_unit_key=parent_uk, corpus='demo', stage='runtime',
            kind='u_bisect_batch_build', started=st,
        )
        if running_only:
            events.EventSink(store=s, workflow_id=wf, run_id='r', unit_key=build_uk).emit(
                'unit.heartbeat',
                {
                    'phase': 'batch_build',
                    'seq': seq,
                    'layer': layer,
                    'layer_total': total,
                    'slice_start': lo,
                    'slice_end': hi,
                    'split_depth': depth,
                    'is_retest': is_retest,
                    'batch': stems,
                },
            )
            return build_uk, bench_uk
        s.units.finish(build_uk, status='completed', outcome='ok', result=meta, finished=fin)
        s.units.start(
            bench_uk, workflow_id=wf, parent_workflow_id=parent_edd,
            parent_unit_key=build_uk, corpus='demo', stage='runtime',
            kind='u_bisect_batch_bench_classify', started=fin,
        )
        fin2 = f'2026-12-26 03:{(ts_base + 4) // 60:02d}:{(ts_base + 4) % 60:02d}'
        s.units.finish(
            bench_uk, status='completed', outcome='ok',
            result={'outcome': outcome}, finished=fin2,
        )
        return build_uk, bench_uk

    with store.Store(db_path) as s:
        b1, _ = _add_batch(
            s, 1, parent_uk='', stems=[f'src/f{i:02d}.f90' for i in range(1, 6)],
            lo=1, hi=5, total=10, depth=1, outcome='SPLIT', ts_base=0,
        )
        b2, _ = _add_batch(
            s, 2, parent_uk=b1, stems=[f'src/f{i:02d}.f90' for i in range(1, 4)],
            lo=1, hi=3, total=10, depth=2, outcome='PASS', ts_base=10,
        )
        b3, _ = _add_batch(
            s, 3, parent_uk=b1, stems=['src/f04.f90', 'src/f05.f90'],
            lo=4, hi=5, total=10, depth=2, outcome='SPLIT', ts_base=20,
        )
        b4, bench4 = _add_batch(
            s, 4, parent_uk=b3, stems=['src/f04.f90'],
            lo=4, hi=4, total=10, depth=3, outcome='NEEDS_FIX', ts_base=30,
        )
        s.units.start(
            'fix:begin:demo:src/f04.f90:1', workflow_id=fix_wf,
            parent_workflow_id=wf, parent_unit_key=bench4,
            corpus='demo', stage='runtime', kind='fix_begin',
            started='2026-12-26 03:00:35',
        )
        s.units.finish(
            'fix:begin:demo:src/f04.f90:1', status='completed', outcome='ok',
            finished='2026-12-26 03:00:36',
        )
        _add_batch(
            s, 5, parent_uk=b4, stems=['src/f04.f90'],
            lo=4, hi=4, total=10, depth=3, is_retest=True, outcome='PASS', ts_base=40,
        )
        _add_batch(
            s, 6, parent_uk='', stems=[f'src/f{i:02d}.f90' for i in range(6, 11)],
            lo=6, hi=10, total=10, depth=1, ts_base=50, running_only=True,
        )

    snap = projection.collect_snapshot(db_path, recent_units=100)
    merged, active = watch._merge_tree_units(snap, include_active=True)
    tree_data = projection.build_workflow_tree_data(
        merged, active_keys=active, corpora=snap.get('corpora'),
    )
    check_tree_monotonic.assert_tree_monotonic(tree_data)

    tree_widget: Tree = Tree('')
    watch._populate_workflow_tree(tree_widget, snap, lang='zh')
    check_tree_monotonic.assert_rendered_tree_monotonic(tree_widget)

    # Render full tree including collapsed nodes to verify text and markup escaping.
    all_lines: list[tuple[int, str, Any]] = []

    def _collect(node: Any, depth: int = 0) -> None:
        all_lines.append((depth, node.label.plain, node))
        for ch in node.children:
            _collect(ch, depth + 1)

    _collect(tree_widget.root)
    joined = '\n'.join(lbl for _, lbl, _ in all_lines)
    assert '[1-5/10]' in joined
    assert '[1-3/10]' in joined
    assert '[4-5/10]' in joined
    assert '[4/10]' in joined
    assert '[6-10/10]' in joined
    assert '复验批次 #5 L0 [4/10] (f04.f90)' in joined
    assert '拆分' in joined and '需修复' in joined and '通过' in joined

    # Faithful translation: every expandable node starts expanded (no hidden collapse heuristics).
    by_ukey = {
        n.data['data']['unit_key']: n
        for _, _, n in all_lines
        if isinstance(n.data, dict) and n.data.get('kind') == 'unit'
    }
    assert by_ukey[b1].is_expanded is True
    assert by_ukey[b2].is_expanded is True
    assert by_ukey[b3].is_expanded is True
    assert by_ukey[b4].is_expanded is True
    # Node #6 is a leaf while running (no children yet), so Textual marks it non-expandable.
    assert list(by_ukey['bisect:batch_build:demo:6:h1'].children) == []
    assert by_ukey['bisect:batch_build:demo:6:h1'].is_expanded is False

    # Manual collapse state persists across refresh.
    by_ukey[b2].collapse()
    by_ukey[b1].collapse()
    watch._populate_workflow_tree(tree_widget, snap, lang='zh')
    by_ukey_after: dict[str, Any] = {}

    def _map_units(node: Any) -> None:
        if isinstance(node.data, dict) and node.data.get('kind') == 'unit':
            by_ukey_after[node.data['data']['unit_key']] = node
        for ch in node.children:
            _map_units(ch)

    _map_units(tree_widget.root)
    assert by_ukey_after[b2].is_expanded is False
    assert by_ukey_after[b1].is_expanded is False

    # Hover panel shows bisect slice metadata cleanly.
    hover_b4 = watch._build_hover_text({'kind': 'unit', 'data': by_ukey_after[b4].data['data']}, lang='zh').plain
    assert '依赖层: L0' in hover_b4
    assert '二分深度: 第3层' in hover_b4
    assert '切片区间: 4/10' in hover_b4
    assert '父批次: #3' in hover_b4
    assert 'f04.f90' in hover_b4
    hover_b6 = watch._build_hover_text(
        {'kind': 'unit', 'data': by_ukey_after['bisect:batch_build:demo:6:h1'].data['data']}, lang='zh',
    ).plain
    assert '切片区间: 6-10/10' in hover_b6




