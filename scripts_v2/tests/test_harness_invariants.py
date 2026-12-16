"""Tests for ``scripts_v2/util/check_harness_invariants.py`` and worker preflight."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orch import cli as orch_cli  # noqa: E402
from util import check_harness_invariants as gate  # noqa: E402


def test_real_scripts_v2_passes_harness_invariants():
    scripts_v2_dir = Path(__file__).resolve().parents[1]
    assert gate.check_repo(scripts_v2_dir) == []


def test_workflow_determinism_rejects_module_and_defn_imports_allows_client_helper():
    bad_mod = gate.check_source(
        'import sqlite3\nfrom edd import store\n',
        'orch/demo_workflow.py',
    )
    assert any('workflow-determinism' in e and 'sqlite3' in e for e in bad_mod)
    assert any('workflow-determinism' in e and 'edd.store' in e for e in bad_mod)

    bad_defn = gate.check_source(
        'from temporalio import workflow\n'
        '@workflow.defn\n'
        'class DemoWorkflow:\n'
        '    @workflow.run\n'
        '    async def run(self):\n'
        '        import subprocess\n',
        'orch/demo_workflow.py',
    )
    assert any('workflow-determinism' in e and 'subprocess' in e for e in bad_defn)

    # Standalone client helper outside @workflow.defn may perform lazy local imports.
    ok_helper = gate.check_source(
        'from temporalio import workflow\n'
        '@workflow.defn\n'
        'class DemoWorkflow:\n'
        '    pass\n'
        'def build_input():\n'
        '    from edd.store import resolve_corpus\n'
        '    return resolve_corpus\n',
        'orch/demo_workflow.py',
    )
    assert ok_helper == []


def test_projection_readonly_rejects_ui_imports_and_write_sql():
    bad_ui = gate.check_source(
        'import rich\nfrom . import watch\n',
        'edd/projection.py',
    )
    assert any('projection-readonly' in e and 'rich' in e for e in bad_ui)
    assert any('projection-readonly' in e and 'watch' in e for e in bad_ui)

    bad_sql = gate.check_source(
        'def mutate(conn):\n'
        '    conn.execute("UPDATE units SET status = \'aborted\'")\n',
        'edd/projection.py',
    )
    assert any('projection-readonly' in e and 'UPDATE ' in e for e in bad_sql)


def test_bounded_rollback_rejects_repo_wide_git_commands():
    bad_reset = gate.check_source(
        "def wipe(r):\n    return ['git', '-C', r, 'reset', '--hard', 'HEAD']\n",
        'orch/unit.py',
    )
    assert any('bounded-rollback' in e for e in bad_reset)

    bad_checkout = gate.check_source(
        "def wipe(r):\n    return ('git', 'checkout', '--', '.')\n",
        'edd/gitguard.py',
    )
    assert any('bounded-rollback' in e for e in bad_checkout)


def test_single_resolver_and_no_todo_yml_literals():
    bad_resolver = gate.check_source(
        'def _resolve_corpus(c, p):\n    return c\n',
        'orch/fix_activities.py',
    )
    assert any('single-corpus-resolver' in e for e in bad_resolver)

    bad_todo = gate.check_source(
        '"""Docstring mentioning todo_v2.yml is fine."""\n'
        'LEGACY = "todo_v2.yml"\n',
        'edd/verify.py',
    )
    assert len(bad_todo) == 1
    assert 'no-todo-yml' in bad_todo[0]


def test_worker_preflight_passes_clean_and_blocks_violations(tmp_path, monkeypatch):
    repo_root = Path(__file__).resolve().parents[2]
    clean_db = tmp_path / 'clean.db'
    assert orch_cli._run_worker_preflight(repo_root, clean_db) == []

    # 1) Failing invariant blocks _cmd_worker with exit code 2 before run_worker.
    fake_repo = tmp_path / 'bad_repo'
    (fake_repo / 'scripts_v2' / 'util').mkdir(parents=True)
    (fake_repo / 'scripts_v2' / 'orch').mkdir(parents=True)
    (fake_repo / 'scripts_v2' / 'util' / 'check_harness_invariants.py').write_text('', encoding='utf-8')
    (fake_repo / 'scripts_v2' / 'orch' / 'bad_workflow.py').write_text(
        'import sqlite3\n', encoding='utf-8',
    )
    errs = orch_cli._run_worker_preflight(fake_repo, tmp_path / 'absent.db')
    assert any('workflow-determinism' in e for e in errs)

    # 2) Bad Store check fails preflight and stops _cmd_worker before asyncio.run.
    from edd.store import Store

    bad_db = tmp_path / 'bad.db'
    with Store(bad_db):
        pass
    conn = sqlite3.connect(str(bad_db))
    conn.execute('UPDATE meta SET value = "999" WHERE key = "schema_version"')
    conn.commit()
    conn.close()
    db_errs = orch_cli._run_worker_preflight(repo_root, bad_db)
    assert any('db check:' in e for e in db_errs)

    called = {'worker': False}
    monkeypatch.setattr(orch_cli, 'run_worker', lambda **k: called.__setitem__('worker', True))
    rc = orch_cli._cmd_worker(SimpleNamespace(
        repo_root=str(repo_root),
        db=str(bad_db),
        skip_preflight=False,
        address='127.0.0.1:7233',
        namespace='default',
        task_queue='alforce',
        max_workers=1,
        graceful_timeout=10.0,
    ))
    assert rc == 2
    assert called['worker'] is False


def test_monotonic_guardrail_separation_rejects_cheating_and_verifier_imports():
    for rel in ('edd/projection.py', 'edd/watch.py'):
        bad_imp = gate.check_source(
            'from util import check_tree_monotonic\n',
            rel,
        )
        assert any('monotonic-verification-separation' in e for e in bad_imp)

    bad_sort = gate.check_source(
        'def _unit_ts_key(u):\n    return u["started"]\n'
        'def _relocate_concurrent_control_signals():\n    pass\n'
        'def _effective_stage_for_unit(u):\n    return u["stage"]\n',
        'edd/projection.py',
    )
    assert sum('no-forced-projection-reorder' in e for e in bad_sort) == 3

    # monitor.py is verification/audit side and is allowed to import check_tree_monotonic.
    ok_mon = gate.check_source(
        'from util import check_tree_monotonic\n',
        'edd/monitor.py',
    )
    assert ok_mon == []
