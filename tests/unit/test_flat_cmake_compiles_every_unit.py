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

from alcorpora.private_protocol import TREE, CompileEntry, Product, Protocol


def _unit(stem: str, provides=(), uses=(), language='fortran') -> CompileEntry:
    ext = '.f' if language == 'fortran' else '.cpp'
    driver = 'gfortran' if language == 'fortran' else 'c++'
    return CompileEntry(
        directory=TREE, command=f'{driver} -c {stem}{ext} -o {stem}.o',
        file=f'{TREE}/{stem}{ext}', output=f'{TREE}/{stem}.o',
        stem=stem, provides=tuple(provides), uses=tuple(uses),
        language=language)


_UNIT_BLOCK = re.compile(
    r'add_custom_command\(OUTPUT "([^"]+)"(.*?)VERBATIM\)', re.S)


def _unit_deps(text: str) -> dict[str, set[str]]:
    """``{object: {paths it DEPENDS on}}`` for every COMPILE command.

    The replay creates no CMake targets: a unit is an ``add_custom_command``
    whose OUTPUT is its object.  Read the blocks out rather than searching
    the whole file for a stem name — a name also appears in the product that
    links it, so a substring search reports a unit as compiled even when no
    compile command emits its object, which is exactly the bug.
    """
    out: dict[str, set[str]] = {}
    for m in _UNIT_BLOCK.finditer(text):
        obj, body = m.group(1), m.group(2)
        if not obj.endswith('.o'):
            continue
        out[obj] = set(re.findall(r'DEPENDS "([^"]+)"', body))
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
                    stems=('work',)),
            Product(output=f'{TREE}/bin/app', kind='exe', driver='gfortran',
                    stems=('main',), libs=(f'{TREE}/lib/libcore.a',)),
        ],
    )


@pytest.fixture()
def cmake_text(protocol, tmp_path) -> str:
    from alcorpora.flat_cmake import flat_cmake
    out = flat_cmake(protocol, tree=tmp_path / 't',
                     extra_includes=[str(tmp_path)])
    return Path(out).read_text()


def test_a_unit_in_no_product_is_compiled_by_some_target(cmake_text, tmp_path):
    """The regression: `la_constants` vanished and its consumer failed."""
    compiled = _unit_deps(cmake_text)
    assert compiled, 'no compile command emitted anything at all'
    assert f'{tmp_path}/t/constants.o' in compiled, (
        'the module-only unit is in no product and no command compiles it; '
        'its consumers then fail on a missing .mod')


def test_it_joins_every_target_that_uses_its_module(cmake_text, tmp_path):
    """Both consumers, or the one left out is unordered against it.

    The provider's object is a DEPENDENCY of every consumer's compile
    command, so the `.mod` is written before the compile that reads it —
    which is the ordering a Fortran target would otherwise supply.
    """
    compiled = _unit_deps(cmake_text)
    provider = f'{tmp_path}/t/constants.o'
    for consumer in ('work', 'main'):
        obj = f'{tmp_path}/t/{consumer}.o'
        assert provider in compiled[obj], (
            f'{obj} compiles a user of `kinds` but does not depend on its '
            f'provider')


def test_a_module_nothing_uses_is_still_compiled(protocol, tmp_path):
    """No consumer is not the same as no unit."""
    from alcorpora.flat_cmake import flat_cmake
    proto = Protocol(
        compilation=[*protocol.compilation, _unit('lonely', provides=('x',))],
        products=protocol.products)
    out = flat_cmake(proto, tree=tmp_path / 't',
                     extra_includes=[str(tmp_path)])
    text = Path(out).read_text()
    assert f'{tmp_path}/t/lonely.o' in _unit_deps(text), (
        'a unit nobody links and nobody uses vanished')


def test_an_orphan_is_not_compiled_into_a_target_that_does_not_need_it(
        protocol, tmp_path):
    """Once per consumer that needs it -- not once per unrelated unit.

    A module-only unit made a dependency of a command that uses a DIFFERENT
    module would be a needless ordering edge, and it is the corpus's build
    layout being second-guessed.
    """
    from alcorpora.flat_cmake import flat_cmake
    proto = Protocol(
        compilation=[*protocol.compilation,
                     _unit('other', provides=('other_mod',)),
                     _unit('independent', uses=('other_mod',))],
        products=[*protocol.products,
                  Product(output=f'{TREE}/bin/other', kind='exe',
                          driver='gfortran', stems=('independent',))])
    out = flat_cmake(proto, tree=tmp_path / 't',
                     extra_includes=[str(tmp_path)])
    compiled = _unit_deps(Path(out).read_text())
    other = f'{tmp_path}/t/other.o'
    assert other in compiled[f'{tmp_path}/t/independent.o']
    for unrelated in ('constants', 'work', 'main'):
        assert other not in compiled[f'{tmp_path}/t/{unrelated}.o'], (
            f'{unrelated} depends on a provider it does not use')


def test_the_source_variable_is_defined_once_per_stem(protocol, tmp_path):
    """Joining several consumers must not compile the unit twice."""
    from alcorpora.flat_cmake import flat_cmake
    out = flat_cmake(protocol, tree=tmp_path / 't',
                     extra_includes=[str(tmp_path)])
    text = Path(out).read_text()
    assert text.count(f'OUTPUT "{tmp_path}/t/constants.o"') == 1
