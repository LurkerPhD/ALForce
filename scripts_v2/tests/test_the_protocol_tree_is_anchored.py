"""The protocol's ``${TREE}`` must be answered absolutely.

A protocol spells a produced path ``${TREE}/...`` and the VALUE that stands
for is the caller's to supply.  The convert front end answers it through
``scripts_v2.build_plan.protocol_tree`` — the ONE place the question is asked
— and ``config.load_config`` resolves that value against the config's own
directory before anyone sees it (``for key in ('tree_root', ...)``).
``convert_project.load_project_config`` has no such loop, so it took
``protocol_tree`` at its word.

The word was RELATIVE.  Every committed ``f2c_*.json`` spells ``tree_root``
as ``build_<name>``, and both the config and its corpus root live at the repo
root while the protocol sits one level down beside the corpus
(``benchmark/018-arpack-ng/protocol.json``).  A relative value that reaches
``src/compile_commands.py`` is anchored to the PROTOCOL's own parent, so
``${TREE}`` resolved to ``benchmark/018-arpack-ng/build_arpackng/origin_release``
— a path that looks plausible and names nothing (measured; the real tree is
``build_arpackng/origin_release``).

``${CORPUS}`` does not have this defect: ``build_plan.corpus_root`` already
joins ``cfg['_config_dir']``.  Two readers of the same question, two answers;
this pins the one that was wrong.

The layout here is the real one, and it is load-bearing: the protocol is NOT
beside the config, so a relative ``${TREE}`` anchors somewhere the tree is
not.  A protocol written in the config's own directory would pass by
accident and prove nothing.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.github' / 'skills' / 'convert' / 'scripts'))

from scripts_v2.build_plan import corpus_root, protocol_tree  # noqa: E402
import convert_project  # noqa: E402


def _corpus(tmp_path: Path) -> tuple[Path, Path]:
    """A corpus laid out the way the real ones are.

    ``tree`` is where the build tree lives (relative to the CONFIG, which is
    at the root); the protocol sits one level down beside the corpus, not
    beside the config.  That split is what makes a relative ``${TREE}``
    anchor to the wrong place.
    """
    build = tmp_path / 'tree'
    (build / 'gen').mkdir(parents=True)
    corpus = tmp_path / 'benchmark' / '042-x'
    (corpus / 'SRC').mkdir(parents=True)
    a = corpus / 'SRC' / 'a.f'
    a.write_text('      SUBROUTINE A\n      END\n')
    (corpus / 'protocol.json').write_text(json.dumps({
        'protocol_version': 1,
        'comment': 'test fixture — captured paths, placeholders intact',
        'compile_commands': [
            {'directory': '${TREE}/gen',
             'command': 'gfortran -I${TREE}/gen -c ${CORPUS}/SRC/a.f',
             'file': '${CORPUS}/SRC/a.f', 'output': 'a.o', 'stem': 'SRC/a'},
        ],
        'products': [],
    }))
    cfg_path = tmp_path / 'f2c_x.json'
    cfg_path.write_text(json.dumps({
        # Every path RELATIVE to the config, exactly as the committed
        # configs spell them — that is the corpus's portability.
        'tree_root': 'tree',
        'protocol': 'benchmark/042-x/protocol.json',
        'corpus_root': 'benchmark/042-x',
        'target_dir': 'tree',
    }))
    return cfg_path, a


def test_the_protocol_tree_is_absolute_and_names_the_real_tree(tmp_path):
    """``${TREE}`` as the convert front end answers it must be the real tree.

    It is not enough that the value LOOKS like a tree — it has to be one a
    reader can find without knowing the cwd it happens to run in.
    """
    cfg_path, _a = _corpus(tmp_path)
    cfg, _project_dir = convert_project.load_project_config(cfg_path)

    tree = protocol_tree(cfg)
    assert tree is not None
    assert Path(tree).is_absolute(), (
        f'protocol_tree {tree!r} is relative, so every ${{TREE}} resolves '
        f'against whatever cwd the reader had')
    assert Path(tree).resolve() == (tmp_path / 'tree').resolve()
    assert Path(tree).is_dir(), f'{tree} names no tree'


def test_a_protocol_entry_resolves_under_the_real_tree_not_the_corpus(tmp_path):
    """The end of the channel: a known entry's ``directory`` is the build tree.

    ``directory`` is what ``src/compile_commands.py`` anchors a relative
    operand to and what the plan's include dirs are built from, so it is the
    observable that shows the anchor is wrong.
    """
    from alforce.compile_commands import parse_compile_commands

    cfg_path, _a = _corpus(tmp_path)
    cfg, _project_dir = convert_project.load_project_config(cfg_path)

    cmds = parse_compile_commands(Path(cfg['protocol']),
                                  tree_root=protocol_tree(cfg),
                                  corpus_root=corpus_root(cfg))
    assert cmds, 'the fixture entry was not read'
    directory = cmds[0].directory
    real = (tmp_path / 'tree').resolve()
    assert directory == real / 'gen', (
        f'${{TREE}} resolved to {directory}, want {real / "gen"}')
    assert real in directory.parents, (
        f'{directory} is not under the real tree {real}')


def test_the_discover_command_carries_the_real_tree(tmp_path, monkeypatch):
    """The value that reaches ``src/compile_commands.py`` is the absolute one.

    ``--compile-commands-tree-root`` is the front end handing discovery the
    answer; a relative one there is resolved against the protocol's parent,
    which is the silent wrong path this pins.
    """
    cfg_path, a = _corpus(tmp_path)
    cfg, _project_dir = convert_project.load_project_config(cfg_path)
    outdir = tmp_path / 'out' / 'cpp'

    seen: dict = {}

    def _capture(cmd, logf, timeout):
        seen['cmd'] = list(cmd)
        return 0

    monkeypatch.setattr(convert_project, '_stream_subprocess', _capture)
    convert_project.run_pipeline([a], outdir, cfg)
    cmd = seen['cmd']

    assert str(protocol_tree(cfg)) in cmd, cmd
    proc = subprocess.run(cmd + ['--step', 'discover'],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    manifest = json.loads(
        (outdir / '.f2c_work' / 'manifest.json').read_text())
    incs = manifest['files'][0]['flags']['include_dirs']
    real = str((tmp_path / 'tree' / 'gen').resolve())
    assert real in incs, (
        f'the include dir the build uses resolved to {incs}, want {real} '
        f'under the real tree')
