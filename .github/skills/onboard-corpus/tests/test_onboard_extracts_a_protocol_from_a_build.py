"""Onboarding: read a protocol out of a build the corpus already has.

A new corpus must cost as little as possible to add.  The whole design
rests on that: the skill runs ONCE, produces a protocol, and everything
after it is the flow's — no per-corpus Python, no build script written by
hand.

So the extractor reads what the BUILD SYSTEM already knows, through the
build system's own sub-tools, and never parses a manifest itself:

* ``ninja -t targets all``  — enumerate, and name each edge's rule
* ``ninja -t query``        — a target's inputs
* ``ninja -t commands``     — the command a rule runs
* ``ninja -t compdb``       — the compile database, cleaned by CMake

The tests build a SMALL corpus with real cmake+ninja rather than using one
of the shipped corpora: onboarding must be verifiable without a large
third-party tree, and a small build exercises the same sub-tools.

Two properties matter more than coverage:

* the extracted protocol must describe the same units the build compiles —
  not the files a directory scan finds, because those differ (a source that
  no target references is in the tree and not in the build);
* `$` must be escaped when a recorded command is re-rooted, or a protocol
  captured in one tree writes its generated sources back into that tree.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts_v2.private_protocol import TREE, Protocol, check_tree_invariant

pytestmark = pytest.mark.skipif(
    not (shutil.which('cmake') and shutil.which('ninja')),
    reason='needs cmake and ninja')


def _make_corpus(root: Path) -> Path:
    """A tiny Fortran project: a module, a user of it, and a program."""
    src = root / 'source'
    src.mkdir(parents=True)
    (src / 'm_mod.f90').write_text(
        '      module m_alpha\n'
        '        integer, parameter :: answer = 42\n'
        '      end module m_alpha\n')
    (src / 'user.f90').write_text(
        '      subroutine show(n)\n'
        '        use m_alpha\n'
        '        integer n\n'
        '        write(*,*) n * answer\n'
        '      end subroutine show\n')
    (src / 'main.f90').write_text(
        '      program main\n'
        '        call show(2)\n'
        '      end program main\n')
    (root / 'CMakeLists.txt').write_text(
        'cmake_minimum_required(VERSION 3.16)\n'
        'project(demo LANGUAGES Fortran)\n'
        f'add_library(alpha STATIC "{src}/m_mod.f90" "{src}/user.f90")\n'
        f'add_executable(demo "{src}/main.f90")\n'
        'target_link_libraries(demo PRIVATE alpha)\n')
    return src


def _configure(root: Path) -> Path:
    build = root / 'build'
    subprocess.run(['cmake', '-S', str(root), '-B', str(build), '-G', 'Ninja',
                    '-DCMAKE_Fortran_COMPILER=gfortran'],
                   check=True, capture_output=True)
    subprocess.run(['cmake', '--build', str(build)],
                   check=True, capture_output=True)
    return build


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp('onboard_corpus')
    _make_corpus(root)
    return root, _configure(root)


# ── the compile half ──────────────────────────────────────────

def test_it_reads_the_units_the_build_compiles(built):
    from scripts_v2.onboard.extract import extract_protocol
    root, build = built
    proto = extract_protocol(build, tree_root=root)
    stems = {e.stem for e in proto.compilation}
    assert len(stems) == 3, f'expected 3 units, got {sorted(stems)}'


def test_it_does_not_scan_for_sources_the_build_ignores(built):
    """The build is the authority, not the directory.

    A file in the tree that no target references is not a translation unit;
    a scan would include it, and then the flow would build something the
    corpus does not.
    """
    from scripts_v2.onboard.extract import extract_protocol
    root, build = built
    (root / 'source' / 'orphan.f90').write_text(
        '      subroutine nobody\n      end subroutine nobody\n')
    proto = extract_protocol(build, tree_root=root)
    assert 'source/orphan' not in {e.stem for e in proto.compilation}


def test_every_entry_carries_a_usable_command(built):
    from scripts_v2.onboard.extract import extract_protocol
    root, build = built
    proto = extract_protocol(build, tree_root=root)
    for e in proto.compilation:
        assert e.command, f'{e.stem} has no command'
        assert e.file, f'{e.stem} names no source'
        assert 'gfortran' in e.command or 'f95' in e.command


def test_the_variant_is_fortran_for_a_fortran_unit(built):
    from scripts_v2.onboard.extract import extract_protocol
    root, build = built
    proto = extract_protocol(build, tree_root=root)
    assert proto.stems_by_variant('fortran') == {e.stem for e in proto.compilation}


# ── the stem identity ─────────────────────────────────────────

def test_the_stem_has_no_extension(built):
    """`isamax.f` and `isamax.cpp` must be one unit, so the key carries none."""
    from scripts_v2.onboard.extract import extract_protocol
    root, build = built
    proto = extract_protocol(build, tree_root=root)
    for e in proto.compilation:
        assert not e.stem.endswith(('.f', '.f90', '.cpp')), e.stem


# ── the products ──────────────────────────────────────────────

def test_it_records_the_link_products(built):
    from scripts_v2.onboard.extract import extract_protocol
    root, build = built
    proto = extract_protocol(build, tree_root=root)
    kinds = {p.kind for p in proto.products}
    assert 'exe' in kinds, 'the executable was not recorded'
    assert 'archive' in kinds, 'the archive was not recorded'


def test_a_products_members_are_stems_so_a_flip_follows(built):
    """The property that makes the state switch work; see flat_cmake."""
    from scripts_v2.onboard.extract import extract_protocol
    root, build = built
    proto = extract_protocol(build, tree_root=root)
    defined = {e.stem for e in proto.compilation}
    for p in proto.products:
        for m in tuple(p.members) + tuple(p.objects):
            assert m in defined, f'{p.output} names {m!r}, which is not a unit'
            assert not m.endswith(('.o', '.f', '.f90')), (
                f'member {m!r} carries an extension, so it cannot follow a flip')


# ── the module graph ──────────────────────────────────────────

def test_it_records_who_provides_and_uses_each_module(built):
    """A converted unit emits no .mod, so the graph must be known up front."""
    from scripts_v2.onboard.extract import extract_protocol
    root, build = built
    proto = extract_protocol(build, tree_root=root)
    mod = next(e for e in proto.compilation if 'm_mod' in e.stem)
    assert 'm_alpha' in [m.lower() for m in mod.provides]
    user = next(e for e in proto.compilation if 'user' in e.stem)
    assert 'm_alpha' in [m.lower() for m in user.uses]


# ── the protocol must be sound and movable ────────────────────

def test_the_extracted_protocol_has_no_problems(built):
    from scripts_v2.onboard.extract import extract_protocol
    root, build = built
    proto = extract_protocol(build, tree_root=root)
    assert proto.problems() == []


def test_recorded_commands_are_re_rooted_to_the_placeholder(built):
    """What a command WRITES goes under the placeholder; what it READS does not.

    Both halves are load-bearing, and the second is easy to get wrong in the
    other direction: replacing the root as a substring rewrites every path in
    the line, so a header in a directory the build generates at CONFIGURE time
    — or a third-party library, or any resource that is not a stem — came out
    as `${TREE}/...` and sent the replay looking for something nothing
    recreates.  Measured on MYSTRAN: the build died on a missing `metis.h`
    that the capture tree had all along.

    The rule the protocol states: everything that is not a stem is read from
    the origin tree by ABSOLUTE path.
    """
    from scripts_v2.onboard.extract import extract_protocol
    root, build = built
    proto = extract_protocol(build, tree_root=root)

    # The OUTPUTS of a command must not name the capture tree.
    for e in proto.compilation:
        out = shlex.split(e.command)
        if '-o' in out:
            target = out[out.index('-o') + 1]
            assert str(root) not in target, (
                f'{e.stem}: the command writes into the capture tree: {target}')
    # And every command must be a well-formed spelling either way.
    for e in proto.compilation:
        assert check_tree_invariant(e.command) is None, (
            f'{e.stem}: the re-rooted command is not a well-formed spelling')
    # A READ path keeps its absolute spelling, so the replay finds it.
    reads = [tok for e in proto.compilation
             for tok in shlex.split(e.command) if tok.startswith('-I')]
    assert reads, 'the fixture compiles with no include path'
    assert any(tok[2:].startswith('/') and not tok[2:].startswith(TREE)
               for tok in reads), (
        'every -I was re-rooted, so a resource the replay does not produce '
        'would be looked for in a tree that never had it')


def test_it_survives_a_json_round_trip(built, tmp_path):
    from scripts_v2.onboard.extract import extract_protocol
    root, build = built
    proto = extract_protocol(build, tree_root=root)
    path = tmp_path / 'p.json.gz'
    proto.save(path)
    back = Protocol.load(path)
    assert {e.stem for e in back.compilation} == \
        {e.stem for e in proto.compilation}
    assert len(back.products) == len(proto.products)
