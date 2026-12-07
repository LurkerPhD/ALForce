from contextlib import closing
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from scripts_v2 import build_impact_index as impact_index
from scripts_v2.build_impact_index import changed_qualnames, qualnames_for_lines
from scripts_v2.build_test_suites import greedy_set_cover


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ['git', *args], cwd=repo, check=True, capture_output=True, text=True,
    ).stdout


def _init_git_repo(repo: Path) -> None:
    _git(repo, 'init', '-q')
    _git(repo, 'config', 'user.email', 'test@example.com')
    _git(repo, 'config', 'user.name', 'Test User')


def test_executed_lines_map_to_nested_function_body_qualnames():
    source = '''
def outer():
    class Local:
        def method(self):
            return 1
    return Local().method()

value = outer()
'''

    assert qualnames_for_lines(source, {5, 6, 8}) == {
        '<module>', 'outer', 'outer.Local.method'}


def test_import_time_def_and_docstring_lines_map_to_module_not_function():
    source = '''
def never_called(x):
    """Docstring line."""
    y = x + 1
    return y

def single_line(): return 1

@dec
def decorated(
    a=1,
    b=2,
):
    return a + b
'''

    # Executing def headers / docstrings during import must not pollute impact.
    assert qualnames_for_lines(source, {2, 3, 9, 10, 11, 12, 13}) == {'<module>'}
    assert qualnames_for_lines(source, {4}) == {'never_called'}
    assert qualnames_for_lines(source, {7}) == {'single_line'}
    assert qualnames_for_lines(source, {14}) == {'decorated'}


def test_changed_lines_select_only_the_changed_function():
    before = 'def first():\n    return 1\n\ndef second():\n    return 2\n'
    after = 'def first():\n    return 1\n\ndef second():\n    return 3\n'

    assert changed_qualnames(before, after) == {'second'}


def test_signature_or_decorator_diff_still_maps_to_function():
    before = '@dec(1)\ndef decorated(\n    a=1,\n    b=2,\n):\n    return a + b\n'
    after_sig = '@dec(1)\ndef decorated(\n    a=9,\n    b=2,\n):\n    return a + b\n'
    after_dec = '@dec(2)\ndef decorated(\n    a=1,\n    b=2,\n):\n    return a + b\n'

    assert changed_qualnames(before, after_sig) == {'decorated'}
    assert changed_qualnames(before, after_dec) == {'decorated'}


def test_top_level_import_change_is_module_scope():
    before = 'import os\n\ndef run():\n    return 1\n'
    after = 'import sys\n\ndef run():\n    return 1\n'

    assert changed_qualnames(before, after) == {'<module>'}


def test_core_upgrade_files_all_exist_on_disk():
    missing = [rel for rel in sorted(impact_index.DEFAULT_CORE_UPGRADE_FILES)
               if not (impact_index.ROOT / rel).is_file()]
    assert missing == []
    impact_index.load_impact_policy(impact_index.ROOT / 'tests' / 'suites')


def test_greedy_cover_chooses_smallest_high_yield_stem_set():
    coverage = {
        'alpha': {'a', 'b'},
        'beta': {'c', 'd'},
        'gamma': {'a', 'b', 'c'},
        'delta': {'d'},
    }

    selected = greedy_set_cover(coverage, target_ratio=1.0)

    assert selected == ['gamma', 'delta']


def test_real_git_affected_selection_survives_dirty_src_and_rejects_base_drift(
        tmp_path, monkeypatch):
    repo = tmp_path / 'repo'
    (repo / 'src' / 'alforce' / 'passes').mkdir(parents=True)
    (repo / 'src' / 'alforce' / 'lowering').mkdir(parents=True)
    (repo / 'tests' / 'e2e_single').mkdir(parents=True)
    (repo / 'tests' / 'suites').mkdir(parents=True)

    feature = repo / 'src' / 'alforce' / 'passes' / 'feature.py'
    feature.write_text('def changed():\n    return 1\n\ndef other():\n    return 2\n')
    core_ctx = repo / 'src' / 'alforce' / 'passes' / 'pipeline_def.py'
    core_ctx.write_text('CTX = 1\n')
    (repo / 'tests' / 'e2e_single' / 'affected_case.f90').write_text('end\n')
    (repo / 'tests' / 'e2e_single' / 'unrelated_case.f90').write_text('end\n')
    (repo / 'tests' / 'suites' / 'core.txt').write_text('affected_case\nunrelated_case\n')

    _init_git_repo(repo)
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-q', '-m', 'init')

    monkeypatch.setattr(impact_index, 'ROOT', repo)
    monkeypatch.setattr(impact_index, '_tracked_tests', lambda: {
        'affected_case': ([], 'h1'),
        'unrelated_case': ([], 'h2'),
    })

    db_path = repo / 'tests' / 'cache' / 'impact_index.sqlite'
    db_path.parent.mkdir(parents=True, exist_ok=True)
    base_digest = impact_index._git_src_digest('HEAD', repo)
    inv_digest = impact_index._inventory_digest(impact_index._tracked_tests())

    with closing(sqlite3.connect(db_path)) as db, db:
        impact_index._initialize(db)
        impact_index._store_case(
            db, 'affected_case', 'h1',
            ('affected_case', [('src/alforce/passes/feature.py', 'changed')], ''))
        impact_index._store_case(
            db, 'unrelated_case', 'h2',
            ('unrelated_case', [('src/alforce/passes/feature.py', 'other')], ''))
        db.executemany('INSERT INTO meta VALUES(?,?)', [
            ('schema_version', impact_index.SCHEMA_VERSION),
            ('scope', 'complete'),
            ('base_src_digest', base_digest),
            ('inventory_digest', inv_digest),
        ])

    # Edit only changed() in working tree — must NOT raise stale or select unrelated_case!
    feature.write_text('def changed():\n    return 42\n\ndef other():\n    return 2\n')
    selected, reason = impact_index.affected_selection(
        'HEAD', db_path, repo / 'tests' / 'suites')
    assert selected == ['affected_case']
    assert reason == 'coverage-index function selection'

    # Editing pipeline_def.py must escalate to core.txt.
    core_ctx.write_text('CTX = 2\n')
    selected_core, reason_core = impact_index.affected_selection(
        'HEAD', db_path, repo / 'tests' / 'suites')
    assert selected_core == ['affected_case', 'unrelated_case']
    assert reason_core == 'core: core framework file changed'

    # Committing a new base HEAD without updating index must fail as stale base.
    _git(repo, 'add', 'src/')
    _git(repo, 'commit', '-q', '-m', 'advance head')
    feature.write_text('def changed():\n    return 99\n\ndef other():\n    return 2\n')
    with pytest.raises(RuntimeError, match='stale'):
        impact_index.affected_selection('HEAD', db_path, repo / 'tests' / 'suites')


def test_core_framework_change_uses_core_manifest(tmp_path, monkeypatch):
    root = tmp_path / 'repo'
    suites = tmp_path / 'suites'
    suites.mkdir()
    (suites / 'core.txt').write_text('core_case\n')
    monkeypatch.setattr(impact_index, 'ROOT', root)

    def git_result(args, **_kwargs):
        output = b'src/alforce/passes/pipeline_def.py\0' if args[1:3] == ['diff', '--name-only'] else b''
        return subprocess.CompletedProcess(args, 0, stdout=output)

    monkeypatch.setattr(impact_index.subprocess, 'run', git_result)

    selected, reason = impact_index.affected_selection(
        'HEAD', tmp_path / 'unused.sqlite', suites)

    assert selected == ['core_case']
    assert reason == 'core: core framework file changed'


def test_changed_test_inventory_rejects_a_stale_index(tmp_path, monkeypatch):
    root = tmp_path / 'repo'
    monkeypatch.setattr(impact_index, 'ROOT', root)
    monkeypatch.setattr(impact_index, '_git_src_digest', lambda *_a, **_k: 'current')
    monkeypatch.setattr(impact_index, '_tracked_tests', lambda: {
        'case': ([], 'new-input-hash')})

    def git_result(args, **_kwargs):
        output = b'src/feature.py\0' if args[1:3] == ['diff', '--name-only'] else b''
        return subprocess.CompletedProcess(args, 0, stdout=output)

    monkeypatch.setattr(impact_index.subprocess, 'run', git_result)
    db_path = tmp_path / 'stale.sqlite'
    with closing(sqlite3.connect(db_path)) as db, db:
        impact_index._initialize(db)
        db.executemany('INSERT INTO meta VALUES(?,?)', [
            ('schema_version', impact_index.SCHEMA_VERSION),
            ('scope', 'complete'),
            ('base_src_digest', 'current'),
            ('inventory_digest', 'old-input-hash')])

    with pytest.raises(RuntimeError, match='stale'):
        impact_index.affected_selection('HEAD', db_path, tmp_path / 'suites')


@pytest.mark.parametrize('policy', [
    {"core_upgrade_files": ["src/hir/bound_context.py"], "runtime_family": {}},
    {"core_upgrade_files": [], "runtime_family": {"missing.h": "family"}},
])
def test_policy_rejects_missing_paths(tmp_path, policy):
    (tmp_path / 'impact_policy.json').write_text(json.dumps(policy))
    with pytest.raises(FileNotFoundError):
        impact_index.load_impact_policy(tmp_path, root=tmp_path)


def test_runtime_without_policy_escalates_without_index(tmp_path, monkeypatch):
    suites = tmp_path / 'suites'
    suites.mkdir()
    (suites / 'core.txt').write_text('core_case\n')
    monkeypatch.setattr(impact_index, 'ROOT', tmp_path)

    def git_result(args, **_kwargs):
        output = b'src/alforce/runtime/unknown.h\0' if args[1:3] == ['diff', '--name-only'] else b''
        return subprocess.CompletedProcess(args, 0, stdout=output)

    monkeypatch.setattr(impact_index.subprocess, 'run', git_result)
    selected, reason = impact_index.affected_selection('HEAD', tmp_path / 'missing.sqlite', suites)
    assert selected == ['core_case']
    assert reason.startswith('core:')


def test_policy_allows_optional_keys_and_validates_family_manifest(tmp_path):
    repo = tmp_path / 'repo'
    suites = repo / 'tests' / 'suites'
    suites.mkdir(parents=True)
    header = repo / 'src' / 'alforce' / 'runtime' / 'io.h'
    header.parent.mkdir(parents=True)
    header.write_text('')
    policy_path = suites / 'impact_policy.json'
    policy_path.write_text(json.dumps({'core_upgrade_files': []}))
    assert impact_index.load_impact_policy(suites, root=repo)[1] == {}
    policy_path.write_text(json.dumps({'runtime_family': {'io.h': 'io'}}))
    with pytest.raises(FileNotFoundError, match='io.txt'):
        impact_index.load_impact_policy(suites, root=repo)
    (suites / 'families').mkdir()
    (suites / 'families' / 'io.txt').write_text('case\n')
    assert impact_index.load_impact_policy(suites, root=repo)[1] == {'io.h': 'io'}


@pytest.mark.parametrize('policy', [
    [], {'core_upgrade_files': 'src/a.py'}, {'core_upgrade_files': [1]},
    {'runtime_family': []}, {'runtime_family': {'x.h': 1}},
])
def test_policy_rejects_wrong_types(tmp_path, policy):
    (tmp_path / 'impact_policy.json').write_text(json.dumps(policy))
    with pytest.raises(ValueError):
        impact_index.load_impact_policy(tmp_path, root=tmp_path)
