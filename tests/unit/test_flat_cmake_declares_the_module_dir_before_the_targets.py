"""The module directory has to be declared BEFORE any target exists.

`CMAKE_Fortran_MODULE_DIRECTORY` is read when CMake CREATES a target, so a
`set()` emitted after the targets is dead code — it looks like a declaration
and does nothing.

Measured on the real corpus: the flat CMakeLists set it at line 16850 while
the first target was created at line 13479, so all 1306 `.mod` files landed
in the build root instead of the declared `<tree>/bin/mod`.  The build still
succeeded, because everything landed in one directory and CMake searches
that one too — which is exactly why it went unnoticed.

The ordering matters beyond tidiness: the module directory is what replaces
the `-J`/`-module` flag the unit options had removed (see the flag table),
so a dead `set()` means the flags were dropped and nothing took over.
"""

from __future__ import annotations

import re
from pathlib import Path

from alcorpora.private_protocol import TREE, CompileEntry, Product, Protocol


def _unit(stem: str, provides=(), uses=()) -> CompileEntry:
    return CompileEntry(
        directory=TREE, command=f'gfortran -c {stem}.f -o {stem}.o',
        file=f'{TREE}/{stem}.f', output=f'{TREE}/{stem}.o',
        stem=stem, provides=tuple(provides), uses=tuple(uses),
        language='fortran')


def _protocol() -> Protocol:
    return Protocol(
        compilation=[_unit('kinds', provides=('kinds_mod',)),
                     _unit('user', uses=('kinds_mod',))],
        products=[Product(output=f'{TREE}/lib/libx.a', kind='archive',
                          stems=('kinds', 'user'))])


def _module_dir_line(text: str) -> int:
    m = re.search(r'^set\(CMAKE_Fortran_MODULE_DIRECTORY ', text, re.M)
    assert m, 'the module directory is not declared at all'
    return text[:m.start()].count('\n')


def _first_target_line(text: str) -> int:
    # The replay creates no CMake targets: each unit and each product is an
    # `add_custom_command`.  The first such command is the first thing that
    # consumes the module directory, which is the same ordering question.
    m = re.search(r'^(add_library|add_executable|add_custom_command)\(',
                  text, re.M)
    assert m, 'no target at all'
    return text[:m.start()].count('\n')


def test_the_module_dir_is_set_before_the_first_target(tmp_path):
    from alcorpora.flat_cmake import flat_cmake
    out = flat_cmake(_protocol(), tree=tmp_path / 't',
                     extra_includes=[str(tmp_path)])
    text = Path(out).read_text()
    assert _module_dir_line(text) < _first_target_line(text), (
        'CMAKE_Fortran_MODULE_DIRECTORY is set after the first target, so '
        'CMake never reads it and every .mod lands in the build root')


def test_it_still_points_at_the_generators_own_bin_dir(tmp_path):
    """Early is not enough — it must be the directory this generator chose."""
    from alcorpora.flat_cmake import flat_cmake
    out = flat_cmake(_protocol(), tree=tmp_path / 't',
                     extra_includes=[str(tmp_path)])
    text = Path(out).read_text()
    m = re.search(r'^set\(CMAKE_Fortran_MODULE_DIRECTORY "([^"]+)"\)',
                  text, re.M)
    assert m, 'not declared'
    assert m.group(1) == f'{tmp_path}/t/bin/mod', m.group(1)


def test_a_cpp_only_build_declares_no_module_directory(tmp_path):
    """No Fortran, no module directory: the `set()` is conditional for a reason."""
    from alcorpora.flat_cmake import flat_cmake
    proto = Protocol(
        compilation=[CompileEntry(
            directory=TREE, command='c++ -c a.cpp', file=f'{TREE}/a.cpp',
            output=f'{TREE}/a.o', stem='a', language='cpp')],
        products=[Product(output=f'{TREE}/lib/libx.a', kind='archive',
                          stems=('a',))])
    out = flat_cmake(proto, tree=tmp_path / 't',
                     extra_includes=[str(tmp_path)])
    text = Path(out).read_text()
    assert 'CMAKE_Fortran_MODULE_DIRECTORY' not in text
    assert 'Fortran' not in text.split('project(')[1].split(')')[0]
