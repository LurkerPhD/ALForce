"""Tests for MODULE/USE dependency scheduling."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import decision  # noqa: E402
from edd import dependency  # noqa: E402


def _write_parse(tmp_path, files):
    cpp = tmp_path / 'cpp_candidates'
    work = cpp / '.f2c_work'
    work.mkdir(parents=True)
    (work / 'parse.json').write_text(json.dumps({'files': files}))
    return cpp


def _file(source_path, module_name=None, uses=()):
    units = []
    if module_name:
        units.append({'__type__': 'Module', 'name': module_name, 'body': []})
    body = [
        {'__type__': 'UseStmt', 'module_name': use}
        for use in uses
    ]
    if body:
        units.append({'__type__': 'Subroutine', 'name': 's', 'body': body})
    return {'source_path': source_path, 'units': units}


def test_order_puts_consumer_before_producer(tmp_path):
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'consumer' / 'a.f'), uses=['B']),
        _file(str(tmp_path / 'producer' / 'b.f90'), module_name='B'),
    ])
    status = {'consumer/a.f': 'TODO', 'producer/b.f90': 'TODO'}
    deps = dependency.build_index(cpp, status, [], {})
    assert deps.order.index('consumer/a.f') < deps.order.index('producer/b.f90')


def test_producer_blocked_until_consumer_pass(tmp_path):
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'consumer' / 'a.f'), uses=['B']),
        _file(str(tmp_path / 'producer' / 'b.f90'), module_name='B'),
    ])
    status = {'consumer/a.f': 'TODO', 'producer/b.f90': 'TODO'}
    deps = dependency.build_index(cpp, status, [], {})
    assert deps.is_producer('producer/b.f90')
    assert not deps.producer_ready('producer/b.f90', status)
    status['consumer/a.f'] = 'PASS'
    assert deps.producer_ready('producer/b.f90', status)


def test_non_producer_is_always_ready(tmp_path):
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'plain' / 'a.f')),
    ])
    status = {'plain/a.f': 'TODO'}
    deps = dependency.build_index(cpp, status, [], {})
    assert not deps.is_producer('plain/a.f')
    assert deps.producer_ready('plain/a.f', status)


def test_conversion_layers_orders_consumers_first(tmp_path):
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'consumer' / 'a.f'), uses=['B']),
        _file(str(tmp_path / 'producer' / 'b.f90'), module_name='B'),
        _file(str(tmp_path / 'deep' / 'c.f90'), module_name='C', uses=['B']),
        _file(str(tmp_path / 'plain' / 'd.f')),
    ])
    status = {
        'consumer/a.f': 'TODO',
        'producer/b.f90': 'TODO',
        'deep/c.f90': 'TODO',
        'plain/d.f': 'TODO',
    }
    deps = dependency.build_index(cpp, status, [], {})
    layer_of, groups = deps.conversion_layers()
    assert layer_of['consumer/a.f'] == 0
    assert layer_of['plain/d.f'] == 0
    assert layer_of['deep/c.f90'] == 0
    assert layer_of['producer/b.f90'] == 1
    assert set(groups[0]) == {
        'consumer/a.f', 'deep/c.f90', 'plain/d.f'
    }


def test_same_named_private_modules_in_separate_examples_allowed(tmp_path):
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'ex' / 'ex1.f90'), module_name='calfun_mod', uses=['calfun_mod']),
        _file(str(tmp_path / 'ex' / 'ex2.f90'), module_name='calfun_mod', uses=['calfun_mod']),
    ])
    status = {'ex/ex1.f90': 'TODO', 'ex/ex2.f90': 'TODO'}
    deps = dependency.build_index(cpp, status, [], {})
    assert 'calfun_mod' not in deps.module_to_stem
    assert set(deps.order) == {'ex/ex1.f90', 'ex/ex2.f90'}


def test_duplicate_module_with_external_consumer_still_rejected(tmp_path):
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'ex' / 'ex1.f90'), module_name='dup_mod'),
        _file(str(tmp_path / 'ex' / 'ex2.f90'), module_name='dup_mod'),
        _file(str(tmp_path / 'app' / 'main.f90'), uses=['dup_mod']),
    ])
    status = {'ex/ex1.f90': 'TODO', 'ex/ex2.f90': 'TODO', 'app/main.f90': 'TODO'}
    try:
        dependency.build_index(cpp, status, [], {})
    except ValueError as exc:
        assert 'dup_mod' in str(exc)
    else:
        raise AssertionError('ambiguous duplicate module with external consumer was not rejected')


def test_module_cycle_is_rejected(tmp_path):
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'ma' / 'a.f90'), module_name='A', uses=['B']),
        _file(str(tmp_path / 'mb' / 'b.f90'), module_name='B', uses=['A']),
    ])
    status = {'ma/a.f90': 'TODO', 'mb/b.f90': 'TODO'}
    try:
        dependency.build_index(cpp, status, [], {})
    except ValueError as exc:
        assert 'cycle' in str(exc)
    else:
        raise AssertionError('cycle was not detected')


def test_decision_skips_blocked_producer(tmp_path):
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'consumer' / 'a.f'), uses=['B']),
        _file(str(tmp_path / 'producer' / 'b.f90'), module_name='B'),
        _file(str(tmp_path / 'plain' / 'c.f')),
    ])
    status = {'consumer/a.f': 'TODO', 'producer/b.f90': 'TODO',
              'plain/c.f': 'TODO'}
    deps = dependency.build_index(cpp, status, [], {})
    assert decision.select_next_stem(
        status, deps.order, deps) == 'consumer/a.f'


def _file_with_flags(
    source_path, module_name=None, uses=(), *, module_dir=None, include_dirs=()
):
    entry = _file(source_path, module_name=module_name, uses=uses)
    entry['flags'] = {
        'module_dir': module_dir,
        'include_dirs': list(include_dirs),
    }
    return entry


def test_same_named_modules_in_disjoint_module_dirs_resolved_per_target(tmp_path):
    mod_dir_a = str(tmp_path / 'build' / 'target_a')
    mod_dir_b = str(tmp_path / 'build' / 'target_b')
    cpp = _write_parse(tmp_path, [
        _file_with_flags(
            str(tmp_path / 'target_a' / 'test_model.f90'),
            module_name='test_model',
            module_dir=mod_dir_a,
        ),
        _file_with_flags(
            str(tmp_path / 'target_a' / 'main.f90'),
            uses=['test_model'],
            module_dir=mod_dir_a,
            include_dirs=[mod_dir_a],
        ),
        _file_with_flags(
            str(tmp_path / 'target_b' / 'test_model.f90'),
            module_name='test_model',
            module_dir=mod_dir_b,
        ),
        _file_with_flags(
            str(tmp_path / 'target_b' / 'main.f90'),
            uses=['test_model'],
            module_dir=mod_dir_b,
            include_dirs=[mod_dir_b],
        ),
    ])
    status = {
        'target_a/test_model.f90': 'TODO',
        'target_a/main.f90': 'TODO',
        'target_b/test_model.f90': 'TODO',
        'target_b/main.f90': 'TODO',
    }
    deps = dependency.build_index(cpp, status, [], {})
    assert deps.consumers('target_a/test_model.f90') == {'target_a/main.f90'}
    assert deps.consumers('target_b/test_model.f90') == {'target_b/main.f90'}
    assert deps.order.index('target_a/main.f90') < deps.order.index('target_a/test_model.f90')
    assert deps.order.index('target_b/main.f90') < deps.order.index('target_b/test_model.f90')
    assert not deps.producer_ready('target_a/test_model.f90', status)
    status['target_a/main.f90'] = 'PASS'
    assert deps.producer_ready('target_a/test_model.f90', status)
    assert not deps.producer_ready('target_b/test_model.f90', status)


def test_duplicate_module_in_same_visible_module_dir_rejected(tmp_path):
    shared_dir = str(tmp_path / 'build' / 'shared')
    cpp = _write_parse(tmp_path, [
        _file_with_flags(
            str(tmp_path / 'pkg' / 'm1.f90'),
            module_name='dup_mod',
            module_dir=shared_dir,
        ),
        _file_with_flags(
            str(tmp_path / 'pkg' / 'm2.f90'),
            module_name='dup_mod',
            module_dir=shared_dir,
        ),
        _file_with_flags(
            str(tmp_path / 'pkg' / 'main.f90'),
            uses=['dup_mod'],
            module_dir=shared_dir,
        ),
    ])
    status = {
        'pkg/m1.f90': 'TODO',
        'pkg/m2.f90': 'TODO',
        'pkg/main.f90': 'TODO',
    }
    try:
        dependency.build_index(cpp, status, [], {})
    except ValueError as exc:
        assert 'dup_mod' in str(exc)
    else:
        raise AssertionError('duplicate module in shared module_dir was not rejected')
