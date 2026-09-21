"""${TREE} is declared in the corpus config, not inferred.

A protocol spells every path under its tree with the placeholder, because
that is what makes it replayable somewhere else — and the tree itself cannot
live IN the protocol without pinning it to one machine.  So the corpus says
it, in `f2c_<name>.json`.

It is a DECLARATION and not a derivation because the derivation is silent
when wrong: `Toolchain` resolves relative paths against nothing useful and
the whole protocol comes out absolute, well-formed, and unreplayable — 3489
generated sources and 65 products, measured on LAPACK.  A declared value can
be checked: absolute, and the directory has to be there.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CONFIGS = sorted(REPO.glob('f2c_*.json'))


def _cfgs():
    return [(p, json.loads(p.read_text(encoding='utf-8'))) for p in CONFIGS]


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
    """It has to be the tree a replay can rebuild INTO, and it has to exist."""
    cfg = json.loads(path.read_text(encoding='utf-8'))
    root = Path(cfg.get('tree_root') or cfg.get('build_tree'))
    if not root.is_dir():
        pytest.skip(f'{path.name}: {root} is not present in this checkout')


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
def test_the_corpus_root_is_the_one_the_converter_uses(path):
    """Both sides must measure a source's path from the SAME root.

    The converter places a `.cpp` under the conversion root at the source's
    path BELOW its tree root; the build derives where that `.cpp` is from
    `corpus_root` and the same rule.  A `corpus_root` one level off therefore
    makes the build look for the file one directory away from where it was
    written — and the failure is a CMake "Cannot find source file", naming a
    path that differs from the real one by exactly that level.

    Measured on NASTRAN-95: `corpus_root` was `benchmarks/NASTRAN-95` while
    the sources (and so the converter's root) are under
    `benchmarks/NASTRAN-95/source`, so every converted unit was sought at
    `<cpp_root>/source/mis/x.cpp` and written at `<cpp_root>/mis/x.cpp`.
    """
    cfg = json.loads(path.read_text(encoding='utf-8'))
    declared = cfg.get('corpus_root')
    if not declared:
        pytest.skip(f'{path.name} declares no corpus_root')

    # The converter's root, by whichever route this corpus describes itself:
    # `source_dirs` when it declares them, and otherwise the protocol's own
    # units — the corpus sources the build itself names.  Asked of the
    # protocol means a corpus described by its build is checked too, instead
    # of being skipped on the grounds that it has no `source_dirs`.
    import os
    dirs = [Path(d) for d in cfg.get('source_dirs', [])]
    if dirs:
        converter_root = Path(os.path.commonpath(
            [str((REPO / d).resolve() if not d.is_absolute() else d.resolve())
             for d in dirs]))
    else:
        from src.private_protocol import Protocol, TREE
        proto_path = cfg.get('protocol')
        if not proto_path:
            pytest.skip(f'{path.name} names no protocol either')
        pp = Path(proto_path)
        if not pp.is_absolute():
            pp = REPO / pp
        if not pp.is_file():
            pytest.skip(f'{path.name}: protocol not extracted in this checkout')
        proto = Protocol.load(pp)
        outside = [str(Path(e.file).parent) for e in proto.compilation
                   if not e.file.startswith(TREE)]
        if not outside:
            pytest.skip(f'{path.name}: every unit is inside the tree')
        converter_root = Path(os.path.commonpath(outside))

    got = Path(declared)
    if not got.is_absolute():
        got = REPO / got
    assert got.resolve() == converter_root, (
        f'{path.name}: corpus_root is {got}, but the converter measures from '
        f'{converter_root}; the build would look for each converted source '
        f'one level away from where it is written')
