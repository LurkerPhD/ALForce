"""The C++ side has ONE unit per stem, however many builds the Fortran side has.

A build may compile one source more than once — PIC for its shared library
and plain for its static one — and that is TWO units with two objects on the
Fortran side, neither of which can stand in for the other.  The converted
side cannot say the same thing: its object is named after the SOURCE
(``object_path_for``), so every build of a stem converts to one ``.cpp`` and
one object.

Emitting one converted entry per Fortran unit therefore states two units for
one object.  That is not a cosmetic duplication: a build system refuses a
second rule for an output it already has ("attempt to add a custom rule to
output ... which already has a custom rule"), and the merged protocol refuses
itself — `Protocol.problems` reports the stem twice into one object.

WHICH build survives is read from the protocol rather than guessed.  A shared
library can only take the position-independent build (a plain object in one
is ``relocation R_X86_64_PC32 ... can not be used when making a shared
object``), and the products say which objects they link, so the build a
SHARED product names is the one kept.  Every dropped build is reported, so a
lossy conversion is visible instead of surfacing later as a link error.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from alcorpora.private_protocol import (TREE, CompileEntry,  # noqa: E402
                                        Product, Protocol)


def _protocol(tmp_path: Path, *, shared_names: tuple[str, ...]):
    """One source compiled twice: PIC for the shared library, plain for the archive.

    *shared_names* decides which object identity the shared product records —
    the PIC one when the build is honest, and the plain one for the control
    that proves the choice is READ from the protocol and not from a flag this
    code could have re-derived.
    """
    cap = tmp_path / 'cap'
    (cap / 'src').mkdir(parents=True)
    (cap / 'src' / 'x.F90').write_text('      subroutine x\n      end\n')
    pic = f'{TREE}/build/CMakeFiles/shared.dir/x.F90.o'
    plain = f'{TREE}/build/CMakeFiles/static.dir/x.F90.o'
    by_ident = {pic: '-fPIC ', plain: ''}
    compilation = [
        CompileEntry(
            directory=f'{TREE}/build',
            command=(f'gfortran -O2 {by_ident[ident]}-c {cap}/src/x.F90 '
                     f'-o {ident}'),
            file=f'{cap}/src/x.F90', output=ident, stem='x', language='fortran')
        for ident in (pic, plain)
    ]
    products = [
        Product(output=f'{TREE}/build/libx.so', kind='archive', shared=True,
                stems=('x',),
                object_ids=tuple(pic if n == 'pic' else plain
                                 for n in shared_names),
                command='gfortran -shared @{objects} -o libx.so',
                directory=f'{TREE}/build'),
        Product(output=f'{TREE}/build/libx.a', kind='archive', stems=('x',),
                object_ids=(plain,),
                command='ar qc libx.a @{objects}',
                directory=f'{TREE}/build'),
    ]
    proto = Protocol(compilation=compilation, products=products)
    # Written as well as built: the deployment resolves its roots through the
    # protocol FILE (the same one the converter reads), so the fixture has to
    # exist in both forms.
    path = tmp_path / 'protocol_fortran.json'
    path.write_text(json.dumps({
        'protocol_version': 1,
        'compile_commands': [e.to_json() for e in compilation],
        'products': [p.to_json() for p in products],
    }), encoding='utf-8')
    return cap, path, proto, pic, plain


def _deployment(tmp_path: Path, cap: Path, proto: Path):
    from scripts_v2.protocol_variant import Deployment
    return Deployment(tree=tmp_path / 'build',
                      cpp_root=f'{TREE}/cpp_candidates',
                      runtime_include=str(REPO / 'src' / 'alforce'),
                      capture_tree=str(cap),
                      protocol_path=str(proto))


def test_the_converted_side_has_one_unit_where_the_fortran_side_has_two(
        tmp_path: Path):
    """Two Fortran builds, one converted unit — and it must be the PIC one.

    Asserting the count alone would pass with the WRONG build kept, and the
    wrong build is the failure the shared library sees first.  So the kept
    command is checked for the flag the shared product's object was built
    with.
    """
    from scripts_v2.protocol_variant import to_cpp

    cap, proto_path, proto, _, _ = _protocol(tmp_path, shared_names=('pic',))
    mapping = to_cpp(proto, 'gfortran->g++', _deployment(tmp_path, cap, proto_path))
    converted = mapping.protocol

    entries = [e for e in converted.compilation if e.stem == 'x']
    assert len(entries) == 1, (
        f'the C++ side names one object per source, so one unit; got '
        f'{[e.output for e in entries]}')
    assert converted.problems() == [], converted.problems()
    assert '-fPIC' in entries[0].command, (
        f'the build the SHARED product links must survive the conversion:\n'
        f'{entries[0].command}')
    assert any(n.startswith('x:') for n in mapping.notes), (
        f'a dropped build is a fact about the conversion and must be '
        f'reported; notes were {mapping.notes}')


def test_the_choice_is_read_from_the_protocol_not_assumed(tmp_path: Path):
    """The control: a shared product naming the PLAIN object keeps that build.

    Nothing here re-derives "the shared one is PIC" from the flags — the
    object identity the product records is the authority.  A version that
    instead preferred whichever command carried ``-fPIC`` would keep the
    other one here, and the two answers are the difference between reading a
    declaration and guessing at one.
    """
    from scripts_v2.protocol_variant import to_cpp

    cap, proto_path, proto, _, _ = _protocol(tmp_path,
                                             shared_names=('plain',))
    mapping = to_cpp(proto, 'gfortran->g++', _deployment(tmp_path, cap, proto_path))

    entries = [e for e in mapping.protocol.compilation if e.stem == 'x']
    assert len(entries) == 1, [e.output for e in entries]
    assert '-fPIC' not in entries[0].command, (
        f'the plain build is what the shared product named, so it is the one '
        f'kept:\n{entries[0].command}')
    assert any(n.startswith('x:') for n in mapping.notes), mapping.notes
