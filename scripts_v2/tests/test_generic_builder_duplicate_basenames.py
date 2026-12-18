"""Regression tests for duplicate-basename stems in GenericBuilder.

Two translation units in different directories (e.g. ``app/main.f90`` and
``test/unit/main.f90`` in ``027-dftd4``) share the filename ``main``.
``_clear_stranded_objects`` and ``_stem_compiled_as_cpp`` must scope object
lookup to the stem's protocol object path rather than basename-globbing
``build_dir.rglob('main.cpp.o')``.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from alcorpora.private_protocol import TREE

REPO = Path(__file__).resolve().parents[2]


def _make_duplicate_basename_builder(tmp_path: Path):
    from scripts_v2.edd.builder_seam import builder_for

    tree = tmp_path / 'curr'
    for rel in ('app/main.f90', 'test/unit/main.f90'):
        p = tree / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('program p\nend program p\n')

    proto = {
        'protocol_version': 1,
        'comment': 'duplicate basename fixture',
        'compilation': [
            {
                'directory': f'{TREE}/build',
                'command': f'gfortran -c {TREE}/app/main.f90 -o app/CMakeFiles/app.dir/main.f90.o',
                'file': f'{TREE}/app/main.f90',
                'output': 'app/CMakeFiles/app.dir/main.f90.o',
                'stem': 'app/main',
                'variant': 'fortran',
            },
            {
                'directory': f'{TREE}/build',
                'command': f'gfortran -c {TREE}/test/unit/main.f90 -o test/unit/CMakeFiles/tester.dir/main.f90.o',
                'file': f'{TREE}/test/unit/main.f90',
                'output': 'test/unit/CMakeFiles/tester.dir/main.f90.o',
                'stem': 'test/unit/main',
                'variant': 'fortran',
            },
        ],
        'products': [
            {
                'output': f'{TREE}/build/app/app',
                'kind': 'exe',
                'driver': 'gfortran',
                'objects': ['app/main'],
            },
            {
                'output': f'{TREE}/build/test/unit/tester',
                'kind': 'exe',
                'driver': 'gfortran',
                'objects': ['test/unit/main'],
            },
        ],
        'generated_inputs': [],
    }
    proto_path = tmp_path / 'protocol.json'
    proto_path.write_text(json.dumps(proto))
    cand_dir = tmp_path / 'cpp_candidates'
    for rel in ('app/main.cpp', 'test/unit/main.cpp'):
        cp = cand_dir / rel
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_text('// converted\n')

    cfg = {
        'protocol': str(proto_path),
        'target_dir': str(tmp_path),
        'tree_root': str(tree),
        'runtime_include': str(REPO / 'src' / 'alforce'),
        'cpp_root': f'{TREE}/cpp_candidates',
        'driver_pair': 'gfortran->g++',
        'binary_name': 'app',
    }
    return builder_for(cfg, target_dir=tmp_path), tree, cand_dir


def test_clear_stranded_objects_preserves_sibling_with_same_basename(tmp_path: Path) -> None:
    builder, tree, cand_dir = _make_duplicate_basename_builder(tmp_path)
    app_obj = tree / 'obj' / 'app' / 'main.cpp.o'
    test_obj = tree / 'obj' / 'test' / 'unit' / 'main.cpp.o'
    for obj in (app_obj, test_obj):
        obj.parent.mkdir(parents=True, exist_ok=True)
        obj.write_bytes(b'obj')

    # test/unit/main.f90 leaves the converted set; app/main.f90 stays PASS.
    state_map = {'app/main.f90': 'PASS', 'test/unit/main.f90': 'TODO'}
    prev_converted = {'app/main.f90', 'test/unit/main.f90'}
    builder._clear_stranded_objects(tree, state_map, prev_converted)

    assert app_obj.is_file(), 'sibling app/main.cpp.o must NOT be deleted when test/unit/main flips'
    assert not test_obj.exists(), 'flipped-out test/unit/main.cpp.o must be removed'
    assert builder._stem_compiled_as_cpp(tree, 'app/main.f90', cand_dir)


def test_stem_compiled_as_cpp_does_not_credit_sibling_basename_object(tmp_path: Path) -> None:
    builder, tree, cand_dir = _make_duplicate_basename_builder(tmp_path)
    test_obj = tree / 'obj' / 'test' / 'unit' / 'main.cpp.o'
    test_obj.parent.mkdir(parents=True, exist_ok=True)
    test_obj.write_bytes(b'obj')
    now = time.time()
    os.utime(cand_dir / 'app' / 'main.cpp', (now - 10, now - 10))
    os.utime(test_obj, (now, now))

    assert not builder._stem_compiled_as_cpp(tree, 'app/main.f90', cand_dir)

    app_obj = tree / 'obj' / 'app' / 'main.cpp.o'
    app_obj.parent.mkdir(parents=True, exist_ok=True)
    app_obj.write_bytes(b'obj')
    os.utime(app_obj, (now, now))
    assert builder._stem_compiled_as_cpp(tree, 'app/main.f90', cand_dir)


def test_state_for_stems_prefers_exact_match_independent_of_order() -> None:
    from scripts_v2.edd import flip

    by_stem = {
        'app/main': {},
        'build/_deps/mctc-lib-src/app/main': {},
        'test/unit/main': {},
        'build/_deps/multicharge-src/test/unit/main': {},
    }
    # Order A: longer stem before shorter suffix-colliding stem (sorted order!)
    state_a = {
        'app/main.f90': 'TODO',
        'build/_deps/mctc-lib-src/app/main.f90': 'TODO',
        'build/_deps/multicharge-src/test/unit/main.f90': 'PASS',
        'test/unit/main.f90': 'TODO',
    }
    # Order B: reversed
    state_b = dict(reversed(list(state_a.items())))

    for st_map in (state_a, state_b):
        got = flip._state_for_stems(st_map, by_stem)
        assert got['build/_deps/multicharge-src/test/unit/main'] == 'PASS'
        assert got['test/unit/main'] == 'TODO'
        assert got['app/main'] == 'TODO'
        assert got['build/_deps/mctc-lib-src/app/main'] == 'TODO'

    # Reverse: marking short 'app/main.f90' PASS must not leak onto 'build/_deps/mctc-lib-src/app/main'.
    leak_a = {
        'app/main.f90': 'PASS',
        'build/_deps/mctc-lib-src/app/main.f90': 'TODO',
        'build/_deps/multicharge-src/test/unit/main.f90': 'TODO',
        'test/unit/main.f90': 'TODO',
    }
    got_leak = flip._state_for_stems(leak_a, by_stem)
    assert got_leak['app/main'] == 'PASS'
    assert got_leak['build/_deps/mctc-lib-src/app/main'] == 'TODO'


def test_state_for_stems_suffix_and_basename_fallback_when_no_exact_match() -> None:
    from scripts_v2.edd import flip

    by_stem = {'source/bd/dpdcbd': {}, 'source/user': {}}
    got = flip._state_for_stems({'bd/dpdcbd.f': 'PASS', 'legacy_dir/user.f90': 'WIP'}, by_stem)
    assert got == {'source/bd/dpdcbd': 'PASS', 'source/user': 'WIP'}


def test_generate_with_nested_suffix_main_selects_exact_cpp_stem(tmp_path: Path) -> None:
    from scripts_v2.edd.builder_seam import builder_for

    tree = tmp_path / 'curr'
    for rel in ('test/unit/main.f90', 'build/_deps/multicharge-src/test/unit/main.f90'):
        p = tree / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('program p\nend program p\n')

    proto = {
        'protocol_version': 1,
        'comment': 'nested suffix collision fixture',
        'compilation': [
            {
                'directory': f'{TREE}/build',
                'command': f'gfortran -c {TREE}/build/_deps/multicharge-src/test/unit/main.f90 -o m_main.o',
                'file': f'{TREE}/build/_deps/multicharge-src/test/unit/main.f90',
                'output': 'm_main.o',
                'stem': 'build/_deps/multicharge-src/test/unit/main',
                'variant': 'fortran',
            },
            {
                'directory': f'{TREE}/build',
                'command': f'gfortran -c {TREE}/test/unit/main.f90 -o d_main.o',
                'file': f'{TREE}/test/unit/main.f90',
                'output': 'd_main.o',
                'stem': 'test/unit/main',
                'variant': 'fortran',
            },
        ],
        'products': [
            {
                'output': f'{TREE}/build/multicharge-tester',
                'kind': 'exe',
                'driver': 'gfortran',
                'objects': ['build/_deps/multicharge-src/test/unit/main'],
            },
            {
                'output': f'{TREE}/build/dftd4-tester',
                'kind': 'exe',
                'driver': 'gfortran',
                'objects': ['test/unit/main'],
            },
        ],
        'generated_inputs': [],
    }
    proto_path = tmp_path / 'protocol.json'
    proto_path.write_text(json.dumps(proto))
    cand_dir = tmp_path / 'cpp_candidates'
    for rel in ('test/unit/main.cpp', 'build/_deps/multicharge-src/test/unit/main.cpp'):
        cp = cand_dir / rel
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_text('// converted\n')

    cfg = {
        'protocol': str(proto_path),
        'target_dir': str(tmp_path),
        'tree_root': str(tree),
        'runtime_include': str(REPO / 'src' / 'alforce'),
        'cpp_root': f'{TREE}/cpp_candidates',
        'driver_pair': 'gfortran->g++',
        'binary_name': 'dftd4-tester',
    }
    builder = builder_for(cfg, target_dir=tmp_path)
    state_map = {
        'build/_deps/multicharge-src/test/unit/main.f90': 'PASS',
        'test/unit/main.f90': 'TODO',
    }
    cmake_path, _sel = builder._generate(tree, state_map)
    cmake_text = cmake_path.read_text(encoding='utf-8')
    assert '# build/_deps/multicharge-src/test/unit/main (cpp)' in cmake_text
    assert '# test/unit/main (fortran)' in cmake_text
