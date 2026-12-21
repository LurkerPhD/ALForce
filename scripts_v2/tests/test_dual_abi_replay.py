"""Tests for dual-ABI _abi_i*_r* replay mapping and object_ids remapping."""
from __future__ import annotations

from pathlib import Path
import sys

SCRIPTS_V2 = Path(__file__).resolve().parents[1]
REPO_ROOT = SCRIPTS_V2.parent
if str(SCRIPTS_V2) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_V2))
if str(REPO_ROOT / 'ALCorpora') not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / 'ALCorpora'))

from alcorpora.private_protocol import CompileEntry, Product, Protocol  # noqa: E402
from edd import f2c, flip  # noqa: E402
from protocol_variant import Deployment, merge_variants, to_cpp  # noqa: E402


def _dual_abi_proto() -> Protocol:
    return Protocol(
        compilation=[
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/src/fparser.f',
                command='gfortran -O2 -c ${CORPUS}/src/fparser.f -o src/CMakeFiles/w3emc_4.dir/fparser.f.o',
                output='src/CMakeFiles/w3emc_4.dir/fparser.f.o',
                stem='src/fparser',
                language='fortran',
            ),
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/src/fparser.f',
                command='gfortran -O2 -fdefault-real-8 -c ${CORPUS}/src/fparser.f -o src/CMakeFiles/w3emc_d.dir/fparser.f.o',
                output='src/CMakeFiles/w3emc_d.dir/fparser.f.o',
                stem='src/fparser',
                language='fortran',
            ),
        ],
        products=[
            Product(
                kind='static_lib',
                output='${TREE}/build/src/libw3emc_4.a',
                stems=('src/fparser',),
                object_ids=('${TREE}/build/src/CMakeFiles/w3emc_4.dir/fparser.f.o',),
            ),
            Product(
                kind='static_lib',
                output='${TREE}/build/src/libw3emc_d.a',
                stems=('src/fparser',),
                object_ids=('${TREE}/build/src/CMakeFiles/w3emc_d.dir/fparser.f.o',),
            ),
        ],
    )


def _deploy(tmp_path: Path) -> Deployment:
    return Deployment(
        tree=tmp_path,
        cpp_root='${TREE}/cpp_candidates',
        runtime_include=str(REPO_ROOT / 'src' / 'alforce'),
        corpus_root=str(tmp_path / 'corpus'),
    )


def test_dual_abi_to_cpp_isolates_sources_objects_and_includes(tmp_path: Path) -> None:
    proto = _dual_abi_proto()
    cfg = _deploy(tmp_path)
    mapping = to_cpp(proto, 'gfortran->g++', cfg)

    assert len(mapping.protocol.compilation) == 2
    r4, r8 = mapping.protocol.compilation
    assert r4.file == '${TREE}/cpp_candidates/_abi_i4_r4/src/fparser.cpp'
    assert r8.file == '${TREE}/cpp_candidates/_abi_i4_r8/src/fparser.cpp'
    assert r4.output == '${TREE}/obj/_abi_i4_r4/src/fparser.cpp.o'
    assert r8.output == '${TREE}/obj/_abi_i4_r8/src/fparser.cpp.o'
    assert '-I${TREE}/cpp_candidates/_abi_i4_r4' in r4.command
    assert '-I${TREE}/cpp_candidates/_abi_i4_r8' in r8.command

    assert mapping.object_map == {
        '${TREE}/build/src/CMakeFiles/w3emc_4.dir/fparser.f.o': '${TREE}/obj/_abi_i4_r4/src/fparser.cpp.o',
        '${TREE}/build/src/CMakeFiles/w3emc_d.dir/fparser.f.o': '${TREE}/obj/_abi_i4_r8/src/fparser.cpp.o',
    }

    merged = merge_variants(proto, mapping.protocol)
    assert merged.problems() == []

    # Converted state remaps each product to its matching precision C++ object.
    sel_cpp = flip.select(merged, {'src/fparser': 'PASS'})
    out_cpp = sel_cpp.as_protocol(merged, object_map=mapping.object_map)
    assert out_cpp.products[0].object_ids == ('${TREE}/obj/_abi_i4_r4/src/fparser.cpp.o',)
    assert out_cpp.products[1].object_ids == ('${TREE}/obj/_abi_i4_r8/src/fparser.cpp.o',)

    # Unconverted state keeps Fortran objects untouched.
    sel_ftn = flip.select(merged, {})
    out_ftn = sel_ftn.as_protocol(merged, object_map=mapping.object_map)
    assert out_ftn.products[0].object_ids == ('${TREE}/build/src/CMakeFiles/w3emc_4.dir/fparser.f.o',)
    assert out_ftn.products[1].object_ids == ('${TREE}/build/src/CMakeFiles/w3emc_d.dir/fparser.f.o',)


def test_single_abi_duplicate_builds_stay_deduplicated(tmp_path: Path) -> None:
    proto = Protocol(
        compilation=[
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/src/a.f90',
                command='gfortran -O2 -c ${CORPUS}/src/a.f90 -o src/a_static.f90.o',
                output='src/a_static.f90.o',
                stem='src/a',
                language='fortran',
            ),
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/src/a.f90',
                command='gfortran -O2 -fPIC -c ${CORPUS}/src/a.f90 -o src/a_shared.f90.o',
                output='src/a_shared.f90.o',
                stem='src/a',
                language='fortran',
            ),
        ],
        products=[
            Product(
                kind='shared_lib',
                shared=True,
                output='${TREE}/build/liba.so',
                stems=('src/a',),
                object_ids=('${TREE}/build/src/a_shared.f90.o',),
            ),
        ],
    )
    mapping = to_cpp(proto, 'gfortran->g++', _deploy(tmp_path))
    assert len(mapping.protocol.compilation) == 1
    assert mapping.protocol.compilation[0].file == '${TREE}/cpp_candidates/src/a.cpp'
    assert mapping.protocol.compilation[0].output == '${TREE}/obj/src/a.cpp.o'


def test_candidate_cpp_paths_and_translated_dual_abi(tmp_path: Path) -> None:
    cand = tmp_path / 'cpp_candidates'
    r4 = cand / '_abi_i4_r4' / 'src' / 'foo.cpp'
    r8 = cand / '_abi_i4_r8' / 'src' / 'foo.cpp'
    r4.parent.mkdir(parents=True)
    r8.parent.mkdir(parents=True)
    r4.write_text('int f4() { return 0; }\n', encoding='utf-8')
    r8.write_text('int f8() { return 0; }\n', encoding='utf-8')

    assert f2c.candidate_cpp_paths(cand, 'src/foo.f90') == [r4, r8]
    assert f2c.translated(cand, 'src/foo.f90') is True

    r8.write_text('// Fallback stub - generator failed\n', encoding='utf-8')
    assert f2c.translated(cand, 'src/foo.f90') is False

    # Missing file returns False cleanly.
    assert f2c.candidate_cpp_paths(cand, 'src/missing.f90') == []
    assert f2c.translated(cand, 'src/missing.f90') is False
