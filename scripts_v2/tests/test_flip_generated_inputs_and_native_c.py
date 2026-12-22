"""Tests for flip._state_for_stems skipping native C stems and remapping generated_inputs."""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

SCRIPTS_V2 = Path(__file__).resolve().parents[1]
REPO_ROOT = SCRIPTS_V2.parent
for _p in (SCRIPTS_V2, REPO_ROOT / 'ALCorpora', REPO_ROOT / 'src'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from alcorpora.private_protocol import CompileEntry, Product, Protocol  # noqa: E402
from edd import flip  # noqa: E402
from protocol_variant import Deployment, merge_variants, to_cpp  # noqa: E402


def test_state_for_stems_skips_native_c_stem_collision(tmp_path: Path) -> None:
    """State key 'src/dftbp/common/envcheck.f90' matches the Fortran stem, not envcheck.c."""
    proto = Protocol(
        compilation=[
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/dftbplus/src/dftbp/common/envcheck.c',
                command='gcc -c envcheck.c -o src/dftbp/CMakeFiles/dftbplus.dir/common/envcheck.c.o',
                output='src/dftbp/CMakeFiles/dftbplus.dir/common/envcheck.c.o',
                stem='src/dftbp/common/envcheck',
                language='cpp',
            ),
            CompileEntry(
                directory='${TREE}/build',
                file='${TREE}/build/src/dftbp/common/envcheck.f90',
                command='gfortran -c envcheck.f90 -o src/dftbp/CMakeFiles/dftbplus.dir/common/envcheck.f90.o',
                output='src/dftbp/CMakeFiles/dftbplus.dir/common/envcheck.f90.o',
                stem='build/src/dftbp/common/envcheck',
                uses=('dftbp_common_accuracy',),
                language='fortran',
            ),
            CompileEntry(
                directory='${TREE}/build',
                file='${TREE}/build/src/dftbp/common/accuracy.f90',
                command='gfortran -c accuracy.f90 -o src/dftbp/CMakeFiles/dftbplus.dir/common/accuracy.f90.o',
                output='src/dftbp/CMakeFiles/dftbplus.dir/common/accuracy.f90.o',
                stem='build/src/dftbp/common/accuracy',
                provides=('dftbp_common_accuracy',),
                language='fortran',
            ),
        ],
    )
    dep = Deployment(
        tree=tmp_path / 'curr',
        cpp_root='${TREE}/cpp_candidates',
        runtime_include=str(REPO_ROOT / 'src' / 'alforce'),
        corpus_root=str(tmp_path / 'corpus'),
    )
    mapping = to_cpp(proto, 'gfortran->g++', dep)
    merged = merge_variants(proto, mapping.protocol)

    state = {
        'src/dftbp/common/envcheck.f90': 'PASS',
        'src/dftbp/common/accuracy.f90': 'PASS',
    }
    by_stem = flip.variants_of(merged)
    matched = flip._state_for_stems(state, by_stem)
    assert matched == {
        'build/src/dftbp/common/envcheck': 'PASS',
        'build/src/dftbp/common/accuracy': 'PASS',
    }

    rec = flip.reconcile_state(merged, state, default='fortran')
    assert rec.demoted == []
    sel = flip.select(merged, rec.state, default='fortran')
    assert sel.missing == []
    selected = {(e.stem, e.language, e.file.endswith('.c')) for e in sel.entries}
    assert selected == {
        ('src/dftbp/common/envcheck', 'cpp', True),
        ('build/src/dftbp/common/envcheck', 'cpp', False),
        ('build/src/dftbp/common/accuracy', 'cpp', False),
    }


def test_as_protocol_remaps_generated_input_object_deps_single_abi(tmp_path: Path) -> None:
    """Single-ABI partial flip remaps converted .o deps and keeps Fortran/non-object deps."""
    dd_obj = '${TREE}/build/external/ddlib/CMakeFiles/ddlib_objlib.dir/dd_core.F90.o'
    keep_obj = '${TREE}/build/external/ddlib/CMakeFiles/ddlib_objlib.dir/dd_keep.F90.o'
    proto = Protocol(
        compilation=[
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/external/ddlib/dd_core.F90',
                command=f'gfortran -O2 -c ${{CORPUS}}/external/ddlib/dd_core.F90 -o {dd_obj}',
                output=dd_obj,
                stem='external/ddlib/dd_core',
                language='fortran',
            ),
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/external/ddlib/dd_keep.F90',
                command=f'gfortran -O2 -c ${{CORPUS}}/external/ddlib/dd_keep.F90 -o {keep_obj}',
                output=keep_obj,
                stem='external/ddlib/dd_keep',
                language='fortran',
            ),
        ],
        products=[
            Product(
                output='${TREE}/build/libdd.a',
                kind='static_lib',
                stems=('external/ddlib/dd_core', 'external/ddlib/dd_keep'),
                object_ids=(dd_obj, keep_obj),
                command='ar qc ${TREE}/build/libdd.a @{objects}',
                directory='${TREE}/build',
            ),
        ],
        generated_inputs=[
            {
                'output': '${TREE}/build/src/app/consumer.f90',
                'command': 'cp a b',
                'depends': [
                    '${CORPUS}/src/app/consumer.F90',
                    dd_obj,
                    keep_obj,
                    '${TREE}/build/libdd.a',
                ],
            },
            {
                'output': '${TREE}/build/src/app/no_deps.f90',
                'command': 'cp c d',
            },
        ],
    )
    dep = Deployment(
        tree=tmp_path / 'curr',
        cpp_root='${TREE}/cpp_candidates',
        runtime_include=str(REPO_ROOT / 'src' / 'alforce'),
        corpus_root=str(tmp_path / 'corpus'),
    )
    mapping = to_cpp(proto, 'gfortran->g++', dep)
    merged = merge_variants(proto, mapping.protocol)
    sel = flip.select(merged, {'external/ddlib/dd_core.F90': 'PASS'}, default='fortran')
    out = sel.as_protocol(merged, object_map=mapping.object_map)

    gen_deps = out.generated_inputs[0]['depends']
    assert '${CORPUS}/src/app/consumer.F90' in gen_deps
    assert '${TREE}/build/libdd.a' in gen_deps
    assert keep_obj in gen_deps
    assert dd_obj not in gen_deps
    assert any(d.endswith('dd_core.cpp.o') for d in gen_deps)
    assert out.generated_inputs[1] == proto.generated_inputs[1]


def test_as_protocol_remaps_generated_input_object_deps_dual_abi(tmp_path: Path) -> None:
    """Dual-ABI flip remaps generated_inputs object deps via object_map."""
    obj_4 = 'src/CMakeFiles/w3emc_4.dir/fparser.f.o'
    obj_d = 'src/CMakeFiles/w3emc_d.dir/fparser.f.o'
    proto = Protocol(
        compilation=[
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/src/fparser.f',
                command=f'gfortran -O2 -c ${{CORPUS}}/src/fparser.f -o {obj_4}',
                output=obj_4,
                stem='src/fparser',
                language='fortran',
            ),
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/src/fparser.f',
                command=f'gfortran -O2 -fdefault-real-8 -c ${{CORPUS}}/src/fparser.f -o {obj_d}',
                output=obj_d,
                stem='src/fparser',
                language='fortran',
            ),
        ],
        generated_inputs=[
            {
                'output': '${TREE}/build/gen.f90',
                'command': 'cp a b',
                'depends': [
                    '${TREE}/build/' + obj_4,
                    '${TREE}/build/' + obj_d,
                ],
            },
        ],
    )
    dep = Deployment(
        tree=tmp_path / 'curr',
        cpp_root='${TREE}/cpp_candidates',
        runtime_include=str(REPO_ROOT / 'src' / 'alforce'),
        corpus_root=str(tmp_path / 'corpus'),
    )
    mapping = to_cpp(proto, 'gfortran->g++', dep)
    merged = merge_variants(proto, mapping.protocol)
    sel = flip.select(merged, {'src/fparser': 'PASS'}, default='fortran')
    out = sel.as_protocol(merged, object_map=mapping.object_map)

    gen_deps = out.generated_inputs[0]['depends']
    assert len(gen_deps) == 2
    assert any('_abi_i4_r4' in d and d.endswith('fparser.cpp.o') for d in gen_deps)
    assert any('_abi_i4_r8' in d and d.endswith('fparser.cpp.o') for d in gen_deps)
    assert not any(d.endswith('fparser.f.o') for d in gen_deps)


def test_real_dftbplus_protocol_all_and_partial_flip(tmp_path: Path) -> None:
    """Real 035-dftbplus protocol has 0 Fortran units on all-PASS and 0 stale deps."""
    proto_path = REPO_ROOT / 'benchmark' / '035-dftbplus' / 'protocol.json'
    if not proto_path.is_file():
        pytest.skip('035-dftbplus protocol.json not present')
    proto = Protocol.load(proto_path)
    dep = Deployment(
        tree=tmp_path / 'curr',
        cpp_root='${TREE}/cpp_candidates',
        runtime_include=str(REPO_ROOT / 'src' / 'alforce'),
        corpus_root=str(REPO_ROOT / 'benchmark' / '035-dftbplus'),
    )
    mapping = to_cpp(proto, 'gfortran->g++', dep)
    merged = merge_variants(proto, mapping.protocol)
    assert not merged.problems()

    # Use source-basename-style state keys matching state.db (strip leading 'build/').
    all_pass = {}
    for e in proto.compilation:
        if (e.language or 'fortran') == 'fortran':
            key = e.stem.removeprefix('build/') + '.f90'
            all_pass[key] = 'PASS'
    assert len(all_pass) == 337

    rec = flip.reconcile_state(merged, all_pass, default='fortran')
    assert rec.demoted == []
    sel = flip.select(merged, rec.state, default='fortran')
    assert sel.missing == []
    assert [e for e in sel.entries if (e.language or 'fortran') == 'fortran'] == []
    out_all = sel.as_protocol(merged, object_map=mapping.object_map)
    stale_all = [
        d for g in out_all.generated_inputs for d in (g.get('depends') or ())
        if str(d).endswith(('.F90.o', '.f90.o'))
    ]
    assert stale_all == []

    # Partial flip: force ddcosmo_core to C++ (bypassing reconcile_state, which
    # demotes it alone because Fortran consumers still use its module) and
    # confirm no generated input keeps ddcosmo_core.F90.o.
    sel_p = flip.select(
        merged, {'external/ddcosmo/ddcosmo_core.F90': 'PASS'}, default='fortran',
    )
    out_p = sel_p.as_protocol(merged, object_map=mapping.object_map)
    assert any(
        e.stem == 'external/ddcosmo/ddcosmo_core' and e.language == 'cpp'
        for e in sel_p.entries
    )
    all_deps_p = [
        str(d) for g in out_p.generated_inputs for d in (g.get('depends') or ())
    ]
    assert not any(d.endswith('ddcosmo_core.F90.o') for d in all_deps_p)
    assert any(d.endswith('ddcosmo_core.cpp.o') for d in all_deps_p)
    assert any(d.endswith('ddcosmo_solver.F90.o') for d in all_deps_p)
