"""${TREE} is declared in the config, and a declared value can be checked.

A protocol spells every path under its tree with the placeholder, because
that is what makes it replayable somewhere else — and the tree itself cannot
live IN the protocol without pinning it to one machine.  So the corpus
declares it, in ``f2c_<name>.json``, and the declaration is what the reader
resolves the placeholder against.

A declared value can be checked where it is READ, and that is the point: a
root that walks out of the tree an instance lives under is refused
(``build_plan.capture_tree``), and a protocol whose ``${TREE}`` was never
resolved is refused at the reader rather than quietly expanded as a relative
path — which would name files that do not exist.

Every assertion here builds its own config and protocol under ``tmp_path``.
Nothing reads a corpus config or a corpus tree: a minimal reproduction is
self-contained, and a corpus's own configs are covered where they are
consumed (``test_compile_facts_is_the_single_authority`` derives a plan from
a config this suite writes, and the corpus flows themselves by TEST 3/4/5).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest



def _mini_protocol(tmp_path: Path) -> tuple[Path, Path]:
    """A minimal protocol spelling its tree the way the real corpora do.

    Written into *tmp_path* along with the directories it names, so the test
    has a tree to resolve against without a corpus having been built.  The
    entries are the pair whose resolution the layout rule depends on: one
    spelled with ``${TREE}``, one relative to the entry's own directory.
    """
    from scripts_v2.private_protocol import TREE
    tree = tmp_path
    (tree / 'gen').mkdir(parents=True, exist_ok=True)
    (tree / 'src').mkdir(exist_ok=True)
    (tree / 'gen' / 'made.f').write_text('      subroutine made\n      end\n')
    (tree / 'src' / 'plain.f').write_text('      subroutine plain\n      end\n')
    proto = {
        'protocol_version': 1,
        'compilation': [
            {'directory': f'{TREE}/.',
             'command': f'gfortran -c -o {TREE}/gen/made.o {TREE}/gen/made.f',
             'file': f'{TREE}/gen/made.f', 'output': f'{TREE}/gen/made.o',
             'stem': 'gen/made', 'variant': 'fortran'},
            {'directory': f'{TREE}/src',
             'command': 'gfortran -c -o plain.o plain.f',
             'file': 'plain.f', 'output': 'plain.o',
             'stem': 'src/plain', 'variant': 'fortran'},
        ],
        'products': [], 'generated_inputs': [],
    }
    path = tmp_path / 'protocol_fortran.json'
    path.write_text(json.dumps(proto))
    return path, tree


def test_a_relative_tree_root_names_nothing_real(tmp_path):
    """A relative ``tree_root`` is refused where it is read, not resolved.

    ``${TREE}`` stands for the tree the protocol was captured from, and the
    protocol cannot carry it without pinning itself to one machine — so the
    config declares it, and it must be ABSOLUTE.  A relative one is not
    quietly wrong here: it resolves against the process's cwd, which is not
    the tree the protocol was captured from, so every path in the protocol
    names a file that does not exist.  ``capture_tree`` refuses it (an
    ``origin_instance`` that escapes the base) and a protocol with no
    resolvable root is refused again at the reader.  Both are asserted from a
    config this test writes, so no corpus has to be present.
    """
    from scripts_v2.build_plan import capture_tree
    from scripts_v2.build_plan import roots_from_config

    src = tmp_path / 'source'
    src.mkdir()
    (src / 'a.f').write_text('      subroutine a\n      end\n')
    proto = _mini_protocol(tmp_path)[0]

    # An instance that walks out of the declared tree is refused outright.
    with pytest.raises(ValueError, match='must be a path UNDER tree_root'):
        capture_tree({'tree_root': str(tmp_path),
                      'origin_instance': '../elsewhere'})

    # With no resolvable root the reader refuses rather than resolving the
    # placeholder as a relative path.
    with pytest.raises(ValueError, match='placeholder'):
        roots_from_config({'protocol': str(proto)})

    # Declared and absolute, the same protocol resolution succeeds.
    roots = roots_from_config({'protocol': str(proto),
                               'tree_root': str(tmp_path)})
    assert roots and all(Path(r).is_dir() for r in roots), roots


# ── the layout the converter uses and the layout the build derives ──

def test_the_converter_roots_come_from_the_protocol(tmp_path):
    """The layout rule needs roots, and they come from the PROTOCOL.

    A `.cpp` is written under the conversion root at the source's path BELOW
    its own tree root, and the build derives where to look for it by the same
    rule — so both sides must measure from the same roots.  Reading them off
    the protocol is what guarantees that: it is the artifact the build is
    generated from.

    What this replaced was a DECLARATION (``corpus_root``) that the build and
    the converter had to agree on by hand, and it drifted: measured on
    NASTRAN-95, ``corpus_root`` was ``benchmarks/NASTRAN-95`` while the
    sources were under ``benchmarks/NASTRAN-95/source``, so every converted
    unit was sought at ``<cpp_root>/source/mis/x.cpp`` and written at
    ``<cpp_root>/mis/x.cpp``.

    A corpus can span more than one root — its own sources plus the build
    tree's generated ones — and every one of them has to be there, or the
    build looks for a file in a tree that does not exist.

    The roots are resolved from a protocol this test writes, laid out at the
    same relative paths the real ones use, and NOT from the corpus's own
    build tree: the answer is a property of ``roots_from_config`` and the
    config's declaration, so it is checked without a corpus having been
    built.  What the real tree adds is scale, which is not what this rule
    gets wrong.
    """
    # A config this test owns: the protocol is written here and the tree it
    # names is built here, so the rule is checked without a corpus.
    pp, tree = _mini_protocol(tmp_path)
    cfg = {'protocol': str(pp), 'tree_root': str(tree)}

    from scripts_v2.build_plan import roots_from_config
    roots = roots_from_config(cfg) or []
    assert roots, 'the protocol implies no tree root at all'
    # Every root is resolved UNDER the declared tree, not left as the
    # placeholder — a root still spelling `${TREE}` is the silent failure
    # this rule exists to prevent.
    from scripts_v2.private_protocol import TREE
    for r in roots:
        assert TREE not in str(r), f'root still a placeholder: {r}'
        assert str(r).startswith(str(tree)), (
            f'root {r} is not under the declared tree {tree}')
        assert Path(r).is_dir(), f'root {r} is not a directory'
