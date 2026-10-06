"""A replay must not add a preprocessing step the corpus's build never had.

CMake scans every Fortran source for `use` statements by running a PREPROCESS
pass over it, and that pass is a C preprocessor.  A fixed-form Fortran source
whose comment line happens to contain `/*` then dies:

    C     RESTORE TO ORIGINAL DATA BY REPLACEING !* BY /* IN RDMAP ARRAY
    Error: unterminated comment

Measured on NASTRAN-95: its build compiles every one of its 1830 units in ONE
step (`gfortran -c -o x.o x.f`, no `-cpp`), and the flat build's added scan
turned a valid corpus into a build that fails on a comment.

So the replay declares what the corpus actually does.  When the protocol
records no preprocess edge, no unit goes through one.
"""

from __future__ import annotations

import re
from pathlib import Path

from alcorpora.private_protocol import TREE, CompileEntry, Product, Protocol


def _unit(stem: str, *, preprocess: str = '') -> CompileEntry:
    return CompileEntry(
        directory=TREE, command=f'gfortran -c {stem}.f -o {stem}.o',
        file=f'{TREE}/{stem}.f', output=f'{TREE}/{stem}.o',
        stem=stem, language='fortran', preprocess=preprocess)


def _protocol(preprocess: str = '') -> Protocol:
    return Protocol(
        compilation=[_unit('a', preprocess=preprocess),
                     _unit('b', preprocess=preprocess)],
        products=[Product(output=f'{TREE}/bin/app', kind='exe',
                          driver='gfortran', stems=('a', 'b'))])


def _text(proto: Protocol, tmp_path: Path) -> str:
    from alcorpora.flat_cmake import flat_cmake
    out = flat_cmake(proto, tree=tmp_path / 't',
                     extra_includes=[str(tmp_path)])
    return Path(out).read_text()


def test_a_build_without_preprocess_turns_the_scan_off(tmp_path):
    """The scan is a preprocessor, so a corpus that never preprocessed must
    not acquire one."""
    text = _text(_protocol(), tmp_path)
    assert re.search(r'^set\(CMAKE_Fortran_PREPROCESS\s+OFF\)', text, re.M), (
        'the flat build will preprocess every source, which the corpus did '
        'not do — a fixed-form comment containing /* then fails to compile')


def test_the_scan_is_turned_off_before_the_first_target(tmp_path):
    """CMAKE_Fortran_PREPROCESS is read when a target is CREATED.

    A `set()` after the targets is dead code that looks like a declaration.
    The replay creates no CMake targets — each unit is an
    ``add_custom_command`` — so the first thing that consumes the variable is
    the first compile command.
    """
    text = _text(_protocol(), tmp_path)
    m = re.search(r'^set\(CMAKE_Fortran_PREPROCESS\s+OFF\)', text, re.M)
    first = re.search(r'^(add_library|add_executable|add_custom_command)\(',
                      text, re.M)
    assert m and first and text[:m.start()].count('\n') < \
        text[:first.start()].count('\n')


def test_a_build_that_did_preprocess_keeps_it_on(tmp_path):
    """The other side of the rule: a corpus that DID preprocess needs it.

    LAPACK's units carry a preprocess edge with their `-D` set, and a
    converted unit has no Fortran scan in front of it — so turning the scan
    off wholesale would drop the defines that only that edge carried.
    """
    text = _text(_protocol('gfortran -E -DFOO=1 a.f'), tmp_path)
    assert not re.search(r'^set\(CMAKE_Fortran_PREPROCESS\s+OFF\)', text, re.M)


def test_a_cpp_only_build_says_nothing_about_fortran_preprocessing(tmp_path):
    """No Fortran, no Fortran variable."""
    from alcorpora.private_protocol import CompileEntry
    proto = Protocol(
        compilation=[CompileEntry(
            directory=TREE, command='c++ -c a.cpp', file=f'{TREE}/a.cpp',
            output=f'{TREE}/a.o', stem='a', language='cpp')],
        products=[Product(output=f'{TREE}/lib/libx.a', kind='archive',
                          stems=('a',))])
    text = _text(proto, tmp_path)
    assert 'CMAKE_Fortran_PREPROCESS' not in text
