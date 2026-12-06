"""Every corpus config declares the anchors its protocol needs.

A protocol spells a produced path ``${TREE}/...`` and a corpus path
``${CORPUS}/...``, and NEITHER root lives in the protocol — the config
declares both, so the protocol can be read wherever the corpus is.  A config
that omits one leaves the reader to resolve a placeholder as a RELATIVE path
(``compile_commands._tree_expand`` refuses, but only once something reads it),
and a ``setup_script`` that is missing means a purged corpus cannot be
restored.

This is a guard, not a fixture: it reads the corpus's OWN configs (the ones
the gate discovers), so a newly onboarded corpus is covered the moment its
``f2c_*.json`` exists.  A corpus whose tree is not in this view is SKIPPED
rather than failed — the config is portable, the checkout is not.
"""

from __future__ import annotations

import glob
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = sorted(glob.glob(str(ROOT / 'configs' / 'f2c_*.json'))) or sorted(glob.glob(str(ROOT / 'f2c_*.json')))


def _configs():
    return [(Path(p), json.loads(Path(p).read_text())) for p in CONFIGS]


@pytest.mark.parametrize('path,cfg', _configs(), ids=lambda x: getattr(x, 'name', ''))
def test_the_protocol_and_corpus_root_are_declared_and_resolvable(
        path: Path, cfg: dict):
    assert cfg.get('protocol'), f'{path.name} declares no protocol'
    assert cfg.get('corpus_root'), \
        f'{path.name} declares no corpus_root, so ${{CORPUS}} in its protocol ' \
        f'has nothing to resolve against'

    proto = ROOT / cfg['protocol']
    corpus = ROOT / cfg['corpus_root']
    if not corpus.is_dir():
        pytest.skip(f'{path.name}: corpus not in this view ({corpus})')

    assert proto.is_file(), f'{path.name}: protocol {proto} is not there'
    # The corpus root is the numbered FOLDER the protocol sits beside — its
    # own folder, not the checkout inside it.
    assert proto.parent == corpus, (
        f'{path.name}: protocol sits in {proto.parent} but corpus_root is '
        f'{corpus}; ${{CORPUS}} must name the folder the protocol is written in')


@pytest.mark.parametrize('path,cfg', _configs(), ids=lambda x: getattr(x, 'name', ''))
def test_the_setup_script_is_declared_and_resolvable(path: Path, cfg: dict):
    script = cfg.get('setup_script')
    assert script, f'{path.name} declares no setup_script: a purged corpus ' \
                   f'could not be restored'
    assert (ROOT / script).is_file(), f'{path.name}: {script} is not there'
    for arg in cfg.get('setup_args') or ():
        if arg.endswith('.json'):
            assert (ROOT / arg).is_file(), f'{path.name}: {arg} is not there'


@pytest.mark.parametrize('path,cfg', _configs(), ids=lambda x: getattr(x, 'name', ''))
def test_the_layout_resolves_both_anchors_the_same_way(path: Path, cfg: dict):
    """A build is GENERATED from the layout, so both roots must be absolute.

    ``layout_from_config`` builds the object every generated build reads its
    roots from, and a root left as the config SPELLED it is written verbatim
    into the build's dependency paths — where a relative one resolves against
    the BUILD directory and names a file that is not there.  The failure is
    not at generation: the build stops partway through with "missing and no
    known rule to make it", and the path in that message looks plausible.

    Both anchors are asked, not just the new one, because the defect this
    guards was exactly one of them being resolved and the other passed
    through.
    """
    from scripts_v2.edd import builder_seam

    full = dict(cfg)
    full.setdefault('_config_dir', str(ROOT))
    layout = builder_seam.layout_from_config(full, target_dir=ROOT / 'x')
    assert Path(layout.capture_tree).is_absolute(), \
        f'{path.name}: capture_tree {layout.capture_tree!r} is relative'
    assert Path(layout.corpus_root).is_absolute(), \
        (f'{path.name}: corpus_root {layout.corpus_root!r} is relative, so a '
         f'generated build would resolve ${{CORPUS}} against its own directory')
