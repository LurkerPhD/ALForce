"""The protocol is a compile_commands.json SUPERSET, so the pipeline reads it.

That claim is the whole reason the two halves join: the transpiler takes a
compile database, and a protocol *is* one with more fields — so pointing the
transpiler at a protocol must work by reading `compilation` and ignoring the
rest, with no conversion step in between.

It did not work, and the reason was one placeholder.  A protocol spells a
path UNDER the tree as ``${TREE}/BLAS/SRC/...`` — that spelling is what makes
the protocol replayable in a tree other than the one it was captured from.
The compile-database reader had never seen ``${TREE}``: it resolves a
non-absolute operand against the entry's ``directory``, so

    file      ``${TREE}/BLAS/SRC/blas_64_sources/isamax_64.f``
    directory ``${TREE}/.``

resolved to ``<capture>/build_lapack/${TREE}/${TREE}/BLAS/.../isamax_64.f``,
which is not a file.  Measured on the real corpora before the fix: LAPACK
3489 of 6794 entries, MYSTRAN 570 files and 11282 include directories.

A path that does not exist is the worst shape of wrong here, because the
pipeline's next step is a scan that finds nothing and reports a clean,
empty corpus.

Every test here builds its own protocol and tree under ``tmp_path``.  The
measured corpora above are the HISTORY that motivates the rule, not an input:
a test of this reader must run the same way whether or not a corpus has been
built in this checkout.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("alcorpora.private_protocol")
from alcorpora.private_protocol import TREE

REPO = Path(__file__).resolve().parents[2]


def _write_generated_protocol(tmp_path: Path, *, entries: int = 4) -> tuple:
    """A protocol whose entries are ALL generated files under ``${TREE}``.

    The shape that used to break: a corpus's build tree holds sources the
    build MAKES rather than ships, and the protocol names them with the
    placeholder.  A reader that resolves a placeholder-bearing path against
    the entry's own ``directory`` doubles it — ``<capture>/${TREE}/${TREE}/…``
    — and every one of those names a file that is not there.

    Measured on the real corpora before the fix, which is where the numbers
    in the failure message came from: LAPACK 3489 of 6794 entries, MYSTRAN
    570 files and 11282 include directories.  3489 is the corpus's GENERATED
    half; the other 3305 are shipped sources the protocol deliberately
    leaves absolute.  Both halves are reproduced here at a size that keeps
    the test instant: the property is "no entry resolves to a path that does
    not exist", and it does not depend on how many entries there are.
    """
    tree = tmp_path / 'origin_release'
    out = []
    for i in range(entries):
        rel = f'BLAS/SRC/blas_64_sources/gen{i}_64.f'
        src = tree / rel
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_text(f'      subroutine gen{i}\n      end\n')
        out.append({
            'directory': f'{TREE}/.',
            'command': f'gfortran -c -I{TREE}/include -o {TREE}/{rel}.o '
                       f'{TREE}/{rel}',
            'file': f'{TREE}/{rel}',
            'output': f'{TREE}/{rel}.o',
            'stem': rel[:-2], 'variant': 'fortran'})
    (tree / 'include').mkdir(parents=True, exist_ok=True)

    path = tmp_path / 'protocol_fortran.json'
    path.write_text(json.dumps({
        'protocol_version': 1, 'compilation': out,
        'products': [], 'generated_inputs': []}))
    return path, tree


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
    from alforce.compile_commands import parse_compile_commands
    path, tree = _write_protocol(tmp_path)
    cmds = parse_compile_commands(path, tree_root=tree)
    assert len(cmds) == 2
    for c in cmds:
        assert c.file.is_file(), f'{c.file} is not a file'
    assert {c.file.name for c in cmds} == {'made.f', 'plain.f'}


def test_an_include_dir_resolves_under_the_declared_tree(tmp_path):
    """An include directory that does not exist is a header found elsewhere."""
    from alforce.compile_commands import parse_compile_commands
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
    from alforce.compile_commands import parse_compile_commands
    path, tree = _write_protocol(tmp_path)
    for c in parse_compile_commands(path, tree_root=tree):
        assert str(c.directory) == str(tree) or str(tree) in str(c.directory)
        assert TREE not in str(c.directory), c.directory


def test_a_placeholder_with_no_tree_declared_is_refused(tmp_path):
    """Refused, not resolved wrongly.

    A caller that does not say which tree the placeholder means cannot get
    a right answer, and the wrong one is silent — so it has to be loud.
    """
    from alforce.compile_commands import parse_compile_commands
    path, _ = _write_protocol(tmp_path)
    with pytest.raises(Exception) as exc:
        parse_compile_commands(path)
    assert TREE in str(exc.value)


def test_a_tree_root_produces_no_placeholder_in_any_root(tmp_path):
    """The tree roots a protocol implies are real directories."""
    from alforce.output_layout import roots_from_compile_commands
    path, tree = _write_protocol(tmp_path)
    roots = roots_from_compile_commands(path, tree_root=tree)
    assert roots, 'no roots'
    for r in roots:
        assert TREE not in str(r), r
        assert Path(r).is_dir(), r


# ── the failure that was measured, at minimal size ─────────────
#
# These three used to read `build_lapack/protocol_fortran.json` and resolve
# its 6794 entries against `build_lapack/_origin_release_tmp`.  That is the
# corpus flow's own state, and a captured CHECKOUT path (neither is a tracked
# input), so the tests silently skipped in a fresh checkout — a suite whose
# verdict depended on whether someone had built a corpus.  The properties are
# about `parse_compile_commands`, so they are checked against a protocol this
# file writes.  Scale was never the discriminator: what the reader gets wrong
# is the SHAPE of a placeholder-bearing path, and one entry shows that.

def test_every_generated_protocol_file_resolves_to_a_real_file(tmp_path):
    """The reader must name files that exist, not doubled placeholder paths.

    Before the fix every ``${TREE}``-spelled entry resolved to
    ``<capture>/${TREE}/${TREE}/…`` — measured as 3489 of 6794 on LAPACK —
    and a corpus missing half its units was reported as clean.
    """
    from alforce.compile_commands import parse_compile_commands
    path, tree = _write_generated_protocol(tmp_path)
    cmds = parse_compile_commands(path, tree_root=tree)
    assert cmds, 'read no entries at all'
    missing = [c.file for c in cmds if not c.file.is_file()]
    assert missing == [], f'{len(missing)} of {len(cmds)} resolve nowhere, e.g. {missing[:3]}'


def test_no_entry_survives_with_a_placeholder_in_its_path(tmp_path):
    """The doubled placeholder is the signature of the old resolution."""
    from alforce.compile_commands import parse_compile_commands
    path, tree = _write_generated_protocol(tmp_path)
    for c in parse_compile_commands(path, tree_root=tree):
        assert TREE not in str(c.file), c.file
        assert TREE not in str(c.directory), c.directory


def test_no_entry_is_dropped_in_silence(tmp_path):
    """Every entry the protocol declares comes back; none is quietly lost.

    A reader that resolved only the paths it could make sense of returned a
    corpus that looked healthy and was missing its generated half.
    """
    from alforce.compile_commands import parse_compile_commands
    path, tree = _write_generated_protocol(tmp_path, entries=7)
    assert len(parse_compile_commands(path, tree_root=tree)) == 7
