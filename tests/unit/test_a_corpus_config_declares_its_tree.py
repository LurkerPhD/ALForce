"""${TREE} is declared in the corpus config, not inferred.

A protocol spells every path under its tree with the placeholder, because
that is what makes it replayable somewhere else — and the tree itself cannot
live IN the protocol without pinning it to one machine.  So the corpus says
it, in `f2c_<name>.json`.

It is a DECLARATION and not a derivation because the derivation is silent
when wrong: `Toolchain` resolves relative paths against nothing useful and
the whole protocol comes out absolute, well-formed, and unreplayable — 3489
generated sources and 65 products, measured on LAPACK.  A declared value can
be checked: absolute, and the directory it names can be resolved from it.

Every assertion here reads only what the checkout SHIPS — the configs (which
are tracked) and a protocol the test writes itself under `tmp_path`.  What it
must NOT do is assert on a tree that only exists once a corpus has been
built: that is the corpus flow's own state, it is not committed, and a suite
that depends on it stops being runnable from a fresh checkout.  The corpus
flows are verified by TEST 3/4/5, which build the trees they need.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CONFIGS = sorted(REPO.glob('f2c_*.json'))


def _mini_protocol(tmp_path: Path) -> tuple[Path, Path]:
    """A minimal protocol spelling its tree the way the real corpora do.

    Written into *tmp_path* along with the directories it names, so the test
    has a tree to resolve against without a corpus having been built.  The
    entries are the pair whose resolution the layout rule depends on: one
    spelled with ``${TREE}``, one relative to the entry's own directory.
    """
    from src.private_protocol import TREE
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


def test_there_are_corpus_configs_to_check():
    """A glob over nothing asserts nothing, so the count is asserted first."""
    assert len(CONFIGS) >= 2, f'no f2c_*.json under {REPO}'


@pytest.mark.parametrize('path', CONFIGS, ids=lambda p: p.name)
def test_the_tree_root_is_declared_and_absolute(path):
    cfg = json.loads(path.read_text(encoding='utf-8'))
    root = cfg.get('tree_root') or cfg.get('build_tree')
    assert root, f'{path.name} declares no tree_root'
    assert Path(root).is_absolute(), (
        f'{path.name}: tree_root {root!r} is relative, and a relative root '
        f'silently spells every path in the protocol as absolute')


@pytest.mark.parametrize('path', CONFIGS, ids=lambda p: p.name)
def test_the_declared_tree_is_a_build_tree(path):
    """It has to be the tree a replay can rebuild INTO.

    The tree root is where a corpus's build writes; whether that tree exists
    right now is the corpus flow's business (TEST 3/4/5 build it), not this
    suite's.  What is checked here is the DECLARATION: absolute, and naming a
    directory rather than, say, a file or an empty string.
    """
    cfg = json.loads(path.read_text(encoding='utf-8'))
    root = Path(cfg.get('tree_root') or cfg.get('build_tree'))
    assert root.name, f'{path.name}: tree_root names no directory'
    # It must be spelled as a tree the build owns, not a source directory it
    # would then write into.
    assert root.name.startswith('build_') or root.is_dir(), (
        f'{path.name}: tree_root {root} is neither an existing build tree '
        f'nor named like one (`build_<corpus>`)')


@pytest.mark.parametrize('path', CONFIGS, ids=lambda p: p.name)
def test_the_config_names_its_protocol(path):
    """Where the onboarded protocol is, so the flow can read it as a cc."""
    cfg = json.loads(path.read_text(encoding='utf-8'))
    proto = cfg.get('protocol')
    assert proto, f'{path.name} names no protocol'
    if isinstance(proto, str):
        p = Path(proto)
        if not p.is_absolute():
            p = REPO / p
        # The protocol is an ARTIFACT of running the skill, so it may not be
        # in the checkout; what must hold is that the config says where.
        assert p.suffix == '.json', p


# ── the layout the converter uses and the layout the build derives ──

@pytest.mark.parametrize('path', CONFIGS, ids=lambda p: p.name)
def test_the_converter_roots_come_from_the_protocol(path, tmp_path):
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
    cfg = json.loads(path.read_text(encoding='utf-8'))
    proto_path = cfg.get('protocol')
    if not proto_path:
        pytest.skip(f'{path.name} names no protocol')

    # The corpus's own declaration, redirected at a protocol the test owns.
    pp, tree = _mini_protocol(tmp_path)
    cfg = dict(cfg, protocol=str(pp),
               tree_root=str(tree), origin_instance=None)

    from src.output_layout import roots_from_config
    roots = roots_from_config(cfg) or []
    assert roots, f'{path.name}: the protocol implies no tree root at all'
    # Every root is resolved UNDER the declared tree, not left as the
    # placeholder — a root still spelling `${TREE}` is the silent failure
    # this rule exists to prevent.
    from src.private_protocol import TREE
    for r in roots:
        assert TREE not in str(r), f'{path.name}: root still a placeholder: {r}'
        assert str(r).startswith(str(tree)), (
            f'{path.name}: root {r} is not under the declared tree {tree}')
        assert Path(r).is_dir(), f'{path.name}: root {r} is not a directory'
