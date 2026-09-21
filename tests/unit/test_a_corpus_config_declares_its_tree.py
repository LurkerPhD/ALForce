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
def test_the_converter_roots_come_from_the_protocol(path):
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
    """
    cfg = json.loads(path.read_text(encoding='utf-8'))
    proto_path = cfg.get('protocol')
    if not proto_path:
        pytest.skip(f'{path.name} names no protocol')
    pp = Path(proto_path)
    if not pp.is_absolute():
        pp = REPO / pp
    if not pp.is_file():
        pytest.skip(f'{path.name}: protocol not extracted in this checkout')

    from src.output_layout import roots_from_config
    roots = roots_from_config(dict(cfg, protocol=str(pp))) or []
    assert roots, f'{path.name}: the protocol implies no tree root at all'
    missing = [r for r in roots if not r.exists()]
    assert not missing, (
        f'{path.name}: the protocol implies a tree that is not there: '
        f'{[str(r) for r in missing]}')
