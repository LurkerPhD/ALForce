"""The protocol is a compile_commands.json SUPERSET, so the pipeline reads it.

That claim is the whole reason the two halves join: the transpiler takes a
compile database, and a protocol *is* one with more fields — so pointing the
transpiler at a protocol must work by reading `compilation` and ignoring the
rest, with no conversion step in between.

It does not work, and the reason is one placeholder.  A protocol spells a
path UNDER the tree as ``${TREE}/BLAS/SRC/...`` — that spelling is what makes
the protocol replayable in a tree other than the one it was captured from.
The compile-database reader has never seen ``${TREE}``: it resolves a
non-absolute operand against the entry's ``directory``, so

    file      ``${TREE}/BLAS/SRC/blas_64_sources/isamax_64.f``
    directory ``${TREE}/.``

resolves to ``<capture>/build_lapack/${TREE}/${TREE}/BLAS/.../isamax_64.f``,
which is not a file.  Measured on the real corpora before the fix: LAPACK
3489 of 6794 entries, MYSTRAN 570 files and 11282 include directories.

A path that does not exist is the worst shape of wrong here, because the
pipeline's next step is a scan that finds nothing and reports a clean,
empty corpus.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.private_protocol import TREE

REPO = Path(__file__).resolve().parents[2]
LAPACK_PROTOCOL = REPO / 'build_lapack' / 'protocol_fortran.json'
LAPACK_TREE = REPO / 'build_lapack' / '_origin_release_tmp'


def _write_protocol(tmp_path: Path) -> tuple[Path, Path]:
    """A tiny protocol on disk, with a generated source under the tree."""
    tree = tmp_path / 'tree'
    gen = tree / 'gen'
    gen.mkdir(parents=True)
    (gen / 'made.f').write_text('      subroutine made\n      end\n')
    src = tree / 'src'
    src.mkdir()
    (src / 'plain.f').write_text('      subroutine plain\n      end\n')
    inc = tree / 'include'
    inc.mkdir()

    proto = {
        'protocol_version': 1,
        'compilation': [
            {'directory': f'{TREE}/.',
             'command': f'gfortran -c -I{TREE}/include -o {TREE}/gen/made.o '
                        f'{TREE}/gen/made.f',
             'file': f'{TREE}/gen/made.f',
             'output': f'{TREE}/gen/made.o',
             'stem': 'gen/made', 'variant': 'fortran'},
            {'directory': f'{TREE}/src',
             'command': f'gfortran -c -I{TREE}/include -o plain.o plain.f',
             'file': 'plain.f',
             'output': 'plain.o',
             'stem': 'src/plain', 'variant': 'fortran'},
        ],
        'products': [], 'generated_inputs': [],
    }
    path = tmp_path / 'protocol.json'
    path.write_text(json.dumps(proto))
    return path, tree


def test_a_placeholder_path_resolves_under_the_declared_tree(tmp_path):
    """The one thing that must hold: the file named is a file that exists."""
    from src.compile_commands import parse_compile_commands
    path, tree = _write_protocol(tmp_path)
    cmds = parse_compile_commands(path, tree_root=tree)
    assert len(cmds) == 2
    for c in cmds:
        assert c.file.is_file(), f'{c.file} is not a file'
    assert {c.file.name for c in cmds} == {'made.f', 'plain.f'}


def test_an_include_dir_resolves_under_the_declared_tree(tmp_path):
    """An include directory that does not exist is a header found elsewhere."""
    from src.compile_commands import parse_compile_commands
    path, tree = _write_protocol(tmp_path)
    for c in parse_compile_commands(path, tree_root=tree):
        for d in c.flags.include_dirs:
            assert Path(d).is_dir(), f'{d} is not a directory'
            assert TREE not in d, d


def test_a_tree_root_spelled_as_the_placeholder_is_not_doubled(tmp_path):
    """``${TREE}/.`` as a directory must not become ``<tree>/${TREE}``.

    This is the exact shape the corpus produced: the entry's directory is
    itself spelled with the placeholder.
    """
    from src.compile_commands import parse_compile_commands
    path, tree = _write_protocol(tmp_path)
    for c in parse_compile_commands(path, tree_root=tree):
        assert str(c.directory) == str(tree) or str(tree) in str(c.directory)
        assert TREE not in str(c.directory), c.directory


def test_a_placeholder_with_no_tree_declared_is_refused(tmp_path):
    """Refused, not resolved wrongly.

    A caller that does not say which tree the placeholder means cannot get
    a right answer, and the wrong one is silent — so it has to be loud.
    """
    from src.compile_commands import parse_compile_commands
    path, _ = _write_protocol(tmp_path)
    with pytest.raises(Exception) as exc:
        parse_compile_commands(path)
    assert TREE in str(exc.value)


def test_a_tree_root_produces_no_placeholder_in_any_root(tmp_path):
    """The tree roots a protocol implies are real directories."""
    from src.output_layout import roots_from_compile_commands
    path, tree = _write_protocol(tmp_path)
    roots = roots_from_compile_commands(path, tree_root=tree)
    assert roots, 'no roots'
    for r in roots:
        assert TREE not in str(r), r
        assert Path(r).is_dir(), r


# ── the real corpus: the failure that was measured ─────────────

@pytest.mark.skipif(not LAPACK_PROTOCOL.exists(),
                    reason='LAPACK protocol not present')
def test_every_lapack_protocol_file_resolves_to_a_real_file():
    """Measured before the fix: 3489 keys named files that do not exist.

    Those 3489 are the corpus's GENERATED sources — the ones the build makes
    rather than ships — and they are exactly the files a replay must be able
    to name.  A reader that cannot resolve them reports a corpus missing
    half its units, silently.
    """
    from src.compile_commands import parse_compile_commands
    cmds = parse_compile_commands(LAPACK_PROTOCOL, tree_root=LAPACK_TREE)
    assert cmds, 'read no entries at all'
    missing = [c.file for c in cmds if not c.file.is_file()]
    assert missing == [], f'{len(missing)} of {len(cmds)} resolve nowhere, e.g. {missing[:3]}'


@pytest.mark.skipif(not LAPACK_PROTOCOL.exists(),
                    reason='LAPACK protocol not present')
def test_no_lapack_entry_survives_with_a_placeholder_in_its_path():
    """The doubled placeholder is the signature of the old resolution."""
    from src.compile_commands import parse_compile_commands
    for c in parse_compile_commands(LAPACK_PROTOCOL, tree_root=LAPACK_TREE):
        assert TREE not in str(c.file), c.file
        assert TREE not in str(c.directory), c.directory


@pytest.mark.skipif(not LAPACK_PROTOCOL.exists(),
                    reason='LAPACK protocol not present')
def test_the_unit_count_is_the_corpora_own():
    """LAPACK's protocol has 6794 units; read as a database, all of them.

    A reader that resolved only the shipped sources would return 3305 and
    look perfectly healthy doing it.
    """
    from src.compile_commands import parse_compile_commands
    cmds = parse_compile_commands(LAPACK_PROTOCOL, tree_root=LAPACK_TREE)
    assert len(cmds) == 6794, len(cmds)
