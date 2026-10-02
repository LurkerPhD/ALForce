"""Every unit in the protocol gets compiled, including one that links nowhere.

The protocol's `products` say what LINKS.  A unit can exist without linking
into anything: LAPACK's `la_constants` provides a module and nothing else —
the project builds it in a target whose only product is `la_constants.mod`,
and its object has no global symbols at all.

`flat_cmake` emitted `target_sources` only for a product's members, so such
a unit was dropped from the build entirely, and the replay died in a
CONSUMER: `Fatal Error: Cannot open module file 'la_constants.mod' for
reading`.  The error names a `.mod`, in a file three steps from the cause.

So the rule is: **a unit is compiled because it is a unit**, not because some
product links it.

Where it goes is the second half of the rule, and CROSS-TARGET does not
work: CMake derives Fortran compile order WITHIN a target, so a `.mod`
produced in one target is not ordered against a compile in another.  The
unit therefore joins each target that compiles a unit USING one of its
modules — which is what the project itself does with
`add_library(mod_files OBJECT ${NANMOD} $<TARGET_OBJECTS:const_mod_file>)`.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from scripts_v2.private_protocol import TREE, CompileEntry, Product, Protocol


def _unit(stem: str, provides=(), uses=(), variant='fortran') -> CompileEntry:
    ext = '.f' if variant == 'fortran' else '.cpp'
    driver = 'gfortran' if variant == 'fortran' else 'c++'
    return CompileEntry(
        directory=TREE, command=f'{driver} -c {stem}{ext} -o {stem}.o',
        file=f'{TREE}/{stem}{ext}', output=f'{TREE}/{stem}.o',
        stem=stem, provides=tuple(provides), uses=tuple(uses),
        variant=variant)


def _targets(text: str) -> dict[str, list[str]]:
    """``{target: [source variable names]}`` from the generated CMake.

    Read out of the ``target_sources(...)`` lines rather than by searching
    the whole file for a stem name: a name also appears in its own
    ``set(_src_<stem> ...)`` line, so a substring search reports the unit as
    present even when NO target compiles it -- which is exactly the bug.
    """
    out: dict[str, list[str]] = {}
    for m in re.finditer(r'target_sources\((_prod_\d+)\s+PRIVATE\s+([^)]*)\)',
                         text):
        out.setdefault(m.group(1), []).extend(
            re.findall(r'\$\{(_src_[A-Za-z0-9_]+)\}', m.group(2)))
    return out


@pytest.fixture()
def protocol():
    """A module-only unit, a consumer of it, and a main — one archive.

    The shape is LAPACK's: `constants` provides `kinds`, `work` uses it and
    is in the archive, `main` uses it and is the executable.  `constants` is
    in NO product, and its module is needed by BOTH targets.
    """
    return Protocol(
        compilation=[
            _unit('constants', provides=('kinds',)),
            _unit('work', uses=('kinds',)),
            _unit('main', uses=('kinds',)),
        ],
        products=[
            Product(output=f'{TREE}/lib/libcore.a', kind='archive',
                    members=('work',)),
            Product(output=f'{TREE}/bin/app', kind='exe', driver='gfortran',
                    objects=('main',), libs=(f'{TREE}/lib/libcore.a',)),
        ],
    )


@pytest.fixture()
def cmake_text(protocol, tmp_path) -> str:
    from scripts_v2.flat_cmake import flat_cmake
    out = flat_cmake(protocol, tree=tmp_path / 't',
                     runtime_include=str(tmp_path))
    return Path(out).read_text()


def test_a_unit_in_no_product_is_compiled_by_some_target(cmake_text):
    """The regression: `la_constants` vanished and its consumer failed."""
    targets = _targets(cmake_text)
    assert targets, 'no target compiled anything at all'
    everywhere = [s for srcs in targets.values() for s in srcs]
    assert '_src_constants' in everywhere, (
        'the module-only unit is in no product and no target compiles it; '
        'its consumers then fail on a missing .mod')


def test_it_joins_every_target_that_uses_its_module(cmake_text):
    """Both consumers, or the one left out is unordered against it.

    CMake orders Fortran compiles within a target.  Putting the provider in
    one target and a consumer in another leaves the `.mod` with no ordering
    edge to the compile that reads it, which is the same failure by a
    different route.
    """
    targets = _targets(cmake_text)
    for target, srcs in targets.items():
        if '_src_work' in srcs or '_src_main' in srcs:
            assert '_src_constants' in srcs, (
                f'{target} compiles a user of `kinds` but not its provider')


def test_a_module_nothing_uses_is_still_compiled(protocol, tmp_path):
    """No consumer is not the same as no unit."""
    from scripts_v2.flat_cmake import flat_cmake
    proto = Protocol(
        compilation=[*protocol.compilation, _unit('lonely', provides=('x',))],
        products=protocol.products)
    out = flat_cmake(proto, tree=tmp_path / 't',
                     runtime_include=str(tmp_path))
    text = Path(out).read_text()
    srcs = [s for v in _targets(text).values() for s in v]
    assert '_src_lonely' in srcs, 'a unit nobody links and nobody uses vanished'


def test_an_orphan_is_not_compiled_into_a_target_that_does_not_need_it(
        protocol, tmp_path):
    """Once per target that needs it -- not once per product.

    A module-only unit compiled into a target that uses a DIFFERENT module
    would be a duplicate when it does have symbols, and it is the corpus's
    build layout being second-guessed when it does not.
    """
    from scripts_v2.flat_cmake import flat_cmake
    proto = Protocol(
        compilation=[*protocol.compilation,
                     _unit('other', provides=('other_mod',)),
                     _unit('independent', uses=('other_mod',))],
        products=[*protocol.products,
                  Product(output=f'{TREE}/bin/other', kind='exe',
                          driver='gfortran', objects=('independent',))])
    out = flat_cmake(proto, tree=tmp_path / 't',
                     runtime_include=str(tmp_path))
    targets = _targets(Path(out).read_text())
    for target, srcs in targets.items():
        if '_src_constants' in srcs:
            assert '_src_other' not in srcs, (
                f'{target} gets both providers, though it uses one module')


def test_the_source_variable_is_defined_once_per_stem(protocol, tmp_path):
    """Joining several targets must not redeclare the source."""
    from scripts_v2.flat_cmake import flat_cmake
    out = flat_cmake(protocol, tree=tmp_path / 't',
                     runtime_include=str(tmp_path))
    text = Path(out).read_text()
    assert text.count('set(_src_constants ') == 1
