"""A generated build must be RUNNABLE the way the project runs it.

Building is half of what a corpus's build does.  For a self-verifying corpus
the other half IS the verdict: LAPACK's drivers check their own residuals and
the aggregate table decides, so a generated tree with no test registrations
cannot be verified at all.

Measured: the generated tree linked 7045/7045 objects, and the benchmark died
in 0.022s with

    no CTest registration in build_lapack/curr

because the registrations live in the PROJECT's own CMakeLists and this
generator writes a new one from the protocol.  The old mechanism built in
place, so it inherited them.

The registrations travel in the protocol, captured through the build system's
OWN interface (`ctest --show-only=json-v1`) rather than by parsing the
generated `CTestTestfile.cmake` — that file is CMake's internal format.
"""

from __future__ import annotations

from pathlib import Path

from src.flat_cmake import flat_cmake, reconcile_state
from src.private_protocol import TREE, CompileEntry, Product, Protocol
from src.protocol_variant import merge_variants


def _proto(tests: list[dict]) -> Protocol:
    return Protocol(
        compilation=[
            CompileEntry(directory='/t', command='gfortran -c /t/a.f',
                         file='/t/a.f', output=f'{TREE}/a.o',
                         stem='a', variant='fortran')],
        products=[Product(output=f'{TREE}/bin/x', kind='exe',
                          objects=('a',))],
        tests=tests, comment='t')


_TESTS = [
    {'name': 'driver_dec', 'command': ['/usr/bin/cmake', '-DTEST=' + TREE
                                       + '/bin/xeigtstd', '-P',
                                       '/src/TESTING/runtest.cmake'],
     'working_directory': TREE + '/TESTING'},
    {'name': 'summary', 'command': ['python3', 'lapack_testing.py'],
     'working_directory': TREE, 'depends': ['driver_dec']},
]


def _generate(tmp_path: Path, proto: Protocol) -> str:
    state = reconcile_state(proto, {}, default='fortran').state
    out = flat_cmake(proto, state, tree=tmp_path / 't',
                     runtime_include='/src',
                     name=str(tmp_path / 'CMakeLists.txt'))
    return Path(out).read_text()


def test_a_protocol_with_tests_registers_them(tmp_path):
    text = _generate(tmp_path, _proto(_TESTS))
    assert 'enable_testing()' in text
    assert text.count('add_test(NAME') == 2
    assert text.count('set_tests_properties') == 2


def test_the_registration_is_respelled_against_THIS_tree(tmp_path):
    """A replay must register its OWN artifacts, not the captured tree's."""
    text = _generate(tmp_path, _proto(_TESTS))
    t = tmp_path / 't'
    assert f'-DTEST={t}/bin/xeigtstd' in text
    assert f'WORKING_DIRECTORY "{t}/TESTING"' in text
    assert TREE not in text, 'the placeholder survived into the build'


def test_a_dependency_list_is_emitted_as_one(tmp_path):
    """CTest reports DEPENDS as a LIST; it must not be wrapped in a str()."""
    text = _generate(tmp_path, _proto(_TESTS))
    assert 'DEPENDS "driver_dec"' in text


def test_a_protocol_without_tests_emits_no_registration(tmp_path):
    """Absent declaration, not a default: most corpora have no CTest suite."""
    text = _generate(tmp_path, _proto([]))
    assert 'enable_testing' not in text
    assert 'add_test' not in text


def test_merging_the_two_variants_KEEPS_the_tests(tmp_path):
    """The generator consumes the MERGED protocol.

    A field `merge_variants` drops is not handled elsewhere — it is gone for
    every consumer.  Measured: `tests` (and `own_roots`) were both left
    behind, so the build registered nothing and the scope was silently the
    whole corpus again, neither failure naming the merge.
    """
    from src.protocol_variant import to_cpp, Deployment
    f = _proto(_TESTS)
    dep = Deployment(tree=tmp_path / 't', cpp_root='/cc',
                     runtime_include='/src')
    cpp = to_cpp(f, 'gfortran->g++', dep).protocol
    merged = merge_variants(f, cpp)
    assert len(merged.tests) == 2
    assert merged.own_roots == f.own_roots


def test_tests_survive_a_round_trip_through_the_file(tmp_path):
    p = tmp_path / 'p.json'
    _proto(_TESTS).save(p)
    back = Protocol.load(p)
    assert [t['name'] for t in back.tests] == ['driver_dec', 'summary']
    assert back.tests[1]['depends'] == ['driver_dec']
