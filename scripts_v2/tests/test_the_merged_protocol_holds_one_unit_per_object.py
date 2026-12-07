"""A unit the Fortran protocol already carries is ONE unit after the merge.

The C++ protocol is DERIVED from the Fortran one, and a unit that is already
C++ (a `.c` source the build compiles with the C driver) has no conversion to
do: `to_cpp` carries it through UNCHANGED.  That is the intended behaviour —
the converted variant must keep compiling it — but it also means the entry
now exists on BOTH sides.

Merging the two sides by CONCATENATION therefore states that unit TWICE.
`Protocol.problems` already refuses the result ("the same unit is recorded
twice"), and a build system refuses it too: two `add_custom_command(OUTPUT
<same object>)` blocks are a rule the build cannot add, and the archive ends
up with a duplicate member.  Measured on MYSTRAN: 243 duplicated `.c.o`
blocks (GKlib/METIS/superlu), which is the `multiple definition of
'c_fortran_dgssv_'` link failure.

The merge is a UNION keyed by the unit identity `Protocol.problems` already
uses — ``(stem, language, directory, output)`` — so an entry both sides
agree on is one unit, while two entries that share that identity but differ
are the genuine "two units, one object" conflict and are still reported
rather than silently dropped.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from alcorpora.private_protocol import (TREE, CompileEntry,  # noqa: E402
                                        Product, Protocol)
from scripts_v2.protocol_variant import (Deployment,  # noqa: E402
                                         merge_variants, to_cpp)


def _deployment(tmp_path: Path) -> Deployment:
    return Deployment(tree=tmp_path / 'build',
                      cpp_root=f'{TREE}/cpp_candidates',
                      runtime_include=str(REPO / 'src' / 'alforce'),
                      capture_tree=str(tmp_path / 'cap'))


def _protocol(tmp_path: Path) -> Protocol:
    """One Fortran unit and one C unit, the C one already ``language 'cpp'``.

    That is what a corpus with vendored C (GKlib, METIS, superlu) records,
    and it is the build's own fact — not something the flip invents.
    """
    cap = tmp_path / 'cap'
    (cap / 'src').mkdir(parents=True)
    (cap / 'src' / 'main.f').write_text('      program main\n      end\n')
    (cap / 'src' / 'util.c').write_text('int util(void) { return 0; }\n')
    main_obj = f'{TREE}/build/CMakeFiles/app.dir/src/main.f.o'
    util_obj = f'{TREE}/build/CMakeFiles/app.dir/src/util.c.o'
    compilation = [
        CompileEntry(
            directory=f'{TREE}/build',
            command=(f'gfortran -O2 -c {cap}/src/main.f -o {main_obj}'),
            file=f'{cap}/src/main.f', output='CMakeFiles/app.dir/src/main.f.o',
            stem='src/main', language='fortran', provides=('m_main',)),
        CompileEntry(
            directory=f'{TREE}/build',
            command=f'gcc -O2 -c {cap}/src/util.c -o {util_obj}',
            file=f'{cap}/src/util.c', output='CMakeFiles/app.dir/src/util.c.o',
            stem='src/util', language='cpp'),
    ]
    return Protocol(
        compilation=compilation,
        products=[Product(
            output=f'{TREE}/bin/app', kind='exe', shared=False,
            stems=('src/main', 'src/util'),
            object_ids=(main_obj, util_obj),
            command=f'gfortran {main_obj} {util_obj} -o {TREE}/bin/app',
            directory=f'{TREE}/build')],
    )


def test_a_unit_the_fortran_side_already_carries_is_one_unit(tmp_path: Path):
    """The C unit survives the merge exactly once — not zero, not two.

    Asserting the count alone would pass if the merge DROPPED the C unit,
    and a dropped unit is a build that links nothing for a product which
    names its object — so the entry is checked to be present AND the
    protocol to be one that does not refuse itself.
    """
    proto = _protocol(tmp_path)
    assert proto.problems() == [], proto.problems()

    merged = merge_variants(proto, to_cpp(proto, 'gfortran->g++',
                                          _deployment(tmp_path)).protocol)

    util = [e for e in merged.compilation if e.stem == 'src/util']
    assert len(util) == 1, (
        f'the C unit is already on the Fortran side and `to_cpp` carries it '
        f'through unchanged, so the merge must state it ONCE; got '
        f'{[e.output for e in util]}')
    assert util[0].language == 'cpp', util[0]
    assert merged.problems() == [], (
        'the merged protocol must satisfy its own rule:\n'
        + '\n'.join(merged.problems()))
    # The Fortran unit's two forms are still both there — the merge is not a
    # narrowing.
    stems = sorted({e.stem for e in merged.compilation})
    assert stems == ['src/main', 'src/util'], stems
    assert {e.language for e in merged.compilation if e.stem == 'src/main'} \
        == {'fortran', 'cpp'}


def test_an_unequal_entry_with_the_same_identity_is_surfaced(
        tmp_path: Path):
    """The control: a genuine conflict is KEPT, never silently resolved.

    Two entries sharing ``(stem, language, directory, output)`` while being
    different units is exactly what the identity key cannot distinguish and
    what the protocol must still report.  A union that keyed on the identity
    and threw the second away would turn this into a silent drop — the one
    outcome worse than a duplicate, because nothing downstream could see it.
    """
    proto = _protocol(tmp_path)
    util = next(e for e in proto.compilation if e.stem == 'src/util')
    # Same identity, a DIFFERENT source: two units competing for one object.
    conflict = CompileEntry(
        directory=util.directory,
        command=util.command.replace('util.c', 'util_other.c'),
        file=util.file.replace('util.c', 'util_other.c'),
        output=util.output, stem=util.stem, language='cpp')

    merged = merge_variants(proto, Protocol(compilation=[conflict]))

    util_entries = [e for e in merged.compilation if e.stem == 'src/util']
    assert len(util_entries) == 2, (
        f'a conflict the identity key cannot distinguish must survive the '
        f'merge; got {[e.file for e in util_entries]}')
    assert merged.problems(), (
        'the merged protocol is invalid and must say so rather than drop a '
        'unit')
