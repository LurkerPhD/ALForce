"""Discovery must be told what the protocol's two placeholders mean.

A corpus's protocol is a compile-database superset whose paths are spelled
with ``${TREE}`` / ``${CORPUS}`` — that is what makes it replayable on a
machine other than the one it was captured on.  The VALUES those stand for
are the CALLER's to supply (``alcorpora/tree_anchor.py``), and the two
front ends answer them in one place: ``scripts_v2.build_plan.protocol_tree``
and ``corpus_root``.

They never reached discovery.  Two faces of one defect:

* the hard one — ``convert_project`` handed the pipeline the protocol under
  ``--compile-commands`` and nothing else, so the discover step resolved a
  placeholder as a relative path and REFUSED (``src/compile_commands.py``),
  which killed every corpus, accepted ones included;
* the silent one — the EDD front end (``scripts_v2/edd/config.py``) never
  handed discovery the protocol at all, so no per-file flags existed and
  ``fixed_format`` / ``int_width`` / ``real_width`` / ``defines`` were
  absent from every conversion the incremental flow performed (measured on
  018-arpack-ng: 99 files, 0 carrying ``flags``).

Both are pinned here through the SAME two things the real flow uses: the
command ``convert_project.run_pipeline`` builds, and the discover step that
command runs.  The protocol is written with its placeholders INTACT — an
expanded one would prove nothing, which is why the older
``test_a_protocol_reads_as_a_compile_database`` does not catch this.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]
                       / '.github' / 'skills' / 'convert' / 'scripts'))

from scripts_v2.build_plan import corpus_root, protocol_tree  # noqa: E402
from scripts_v2.edd.config import load_config as load_edd_config  # noqa: E402
import convert_project  # noqa: E402

RUN_PIPELINE = (Path(__file__).resolve().parents[2]
                / 'scripts_v2' / 'run_pipeline.py')


# ── the shape: a protocol nothing has expanded ───────────────────────────

def _corpus(tmp_path: Path) -> tuple[Path, Path, Path]:
    """(config_path, source_a, source_b) with placeholders left alone.

    Two sources so the flags must be PER-FILE: ``a.f`` is compiled with
    ``-i8 -fno-automatic -DALPHA=1`` and ``b.f`` with ``-r8``, and a reader
    that answered every file from one entry would be caught.
    """
    corpus = tmp_path / 'corpus'
    build = tmp_path / 'tree'
    (corpus / 'SRC').mkdir(parents=True)
    (build / 'gen').mkdir(parents=True)
    a = corpus / 'SRC' / 'a.f'
    b = corpus / 'SRC' / 'b.f'
    a.write_text('      SUBROUTINE A\n      END\n')
    b.write_text('      SUBROUTINE B\n      END\n')
    (tmp_path / 'protocol.json').write_text(json.dumps({
        'protocol_version': 1,
        'comment': 'test fixture — captured paths, placeholders intact',
        'compile_commands': [
            {'directory': '${TREE}/gen',
             'command': ('gfortran -i8 -fno-automatic -DALPHA=1 '
                         '-I${TREE}/gen -I${CORPUS}/SRC -c ${CORPUS}/SRC/a.f'),
             'file': '${CORPUS}/SRC/a.f', 'output': 'a.o', 'stem': 'SRC/a'},
            {'directory': '${TREE}/gen',
             'command': ('gfortran -r8 -I${CORPUS}/SRC '
                         '-c ${CORPUS}/SRC/b.f'),
             'file': '${CORPUS}/SRC/b.f', 'output': 'b.o', 'stem': 'SRC/b'},
        ],
        'products': [],
    }))
    cfg_path = tmp_path / 'f2c_x.json'
    cfg_path.write_text(json.dumps({
        'tree_root': str(build),
        'protocol': str(tmp_path / 'protocol.json'),
        'corpus_root': str(corpus),
        'target_dir': str(build),
    }))
    return cfg_path, a, b


def _command_of(monkeypatch, cfg, sources, outdir: Path) -> list[str]:
    """The command ``run_pipeline`` would run, without running it."""
    seen: dict = {}

    def _capture(cmd, logf, timeout):
        seen['cmd'] = list(cmd)
        return 0

    monkeypatch.setattr(convert_project, '_stream_subprocess', _capture)
    convert_project.run_pipeline(list(sources), outdir, cfg)
    return seen['cmd']


def _discover(cmd: list[str], outdir: Path) -> dict:
    """Run *cmd* as a discover-only pass and return its manifest."""
    proc = subprocess.run(list(cmd) + ['--step', 'discover'],
                          capture_output=True, text=True)
    assert proc.returncode == 0, (
        'the discover step the real flow builds failed:\n'
        + proc.stdout + proc.stderr)
    manifest = outdir / '.f2c_work' / 'manifest.json'
    assert manifest.is_file(), f'no manifest at {manifest}'
    return json.loads(manifest.read_text())


def _flags_of(manifest: dict) -> dict[str, dict]:
    return {f['abs_path']: f.get('flags') for f in manifest['files']}


# ── the assertions ───────────────────────────────────────────────────────

def test_discovery_receives_the_protocols_anchors(tmp_path, monkeypatch):
    """The convert front end: the protocol AND what its placeholders mean.

    The protocol cannot carry the two values without pinning itself to the
    machine it was captured on, so the caller supplies them — and until it
    did, discovery refused the file (``ValueError``) rather than guessing.
    """
    cfg_path, a, b = _corpus(tmp_path)
    cfg, _project_dir = convert_project.load_project_config(cfg_path)
    outdir = tmp_path / 'out' / 'cpp'

    cmd = _command_of(monkeypatch, cfg, [a, b], outdir)

    assert '--compile-commands' in cmd, cmd
    assert str(protocol_tree(cfg)) in cmd, (
        f'the protocol spells ${{TREE}} and picks its sources from it; '
        f'the discover command was {cmd!r}')
    assert str(corpus_root(cfg)) in cmd, (
        f'the protocol spells ${{CORPUS}} for the files the build only '
        f'reads; the discover command was {cmd!r}')


def test_every_discovered_file_carries_its_per_file_flags(tmp_path,
                                                          monkeypatch):
    """The end of the channel: ``flags`` on every file, and none raise.

    ``flags`` is what the later steps read for ``fixed_format``,
    ``int_width``, ``real_width``, ``defines`` — absent, they silently take
    the wrong defaults.
    """
    cfg_path, a, b = _corpus(tmp_path)
    cfg, _project_dir = convert_project.load_project_config(cfg_path)
    outdir = tmp_path / 'out' / 'cpp'

    cmd = _command_of(monkeypatch, cfg, [a, b], outdir)
    manifest = _discover(cmd, outdir)
    flags = _flags_of(manifest)

    assert set(flags) == {str(a.resolve()), str(b.resolve())}, flags
    for path, per_file in flags.items():
        assert per_file, f'{path} was discovered with no flags at all'
    # Per-file, not one answer for everyone.
    assert flags[str(a.resolve())]['int_width'] == 8
    assert flags[str(a.resolve())]['fno_automatic'] is True
    assert flags[str(a.resolve())]['defines'] == ['-DALPHA=1']
    assert flags[str(b.resolve())]['real_width'] == 8
    assert flags[str(b.resolve())]['int_width'] == 4


def test_the_edd_front_end_hands_discovery_the_protocol(tmp_path,
                                                        monkeypatch):
    """The incremental flow converts with the build's per-file facts too.

    The EDD front end is a SECOND loader of the same corpus config.  It
    never projected the protocol back to its compile-database role, so its
    conversions ran with no flags while the one-shot converter's had them —
    one corpus, two answers, and the silent one was the incremental flow.
    """
    cfg_path, a, b = _corpus(tmp_path)
    cfg = load_edd_config(cfg_path)
    outdir = tmp_path / 'out' / 'cpp'

    cmd = _command_of(monkeypatch, cfg, [a, b], outdir)

    assert '--compile-commands' in cmd, (
        f'the EDD front end converted with no compile database: {cmd!r}')
    flags = _flags_of(_discover(cmd, outdir))
    assert all(flags.values()), flags


def test_the_protocol_can_supply_the_sources_when_none_are_given(tmp_path):
    """``--compile-commands`` alone is a run: the database names the files.

    That reader resolves the protocol's ``file`` operands too, so it needs
    the same two anchors — without them it refused the file before the
    discover step ever ran.
    """
    cfg_path, a, b = _corpus(tmp_path)
    cfg, _project_dir = convert_project.load_project_config(cfg_path)
    outdir = tmp_path / 'out' / 'cpp'

    proc = subprocess.run(
        [sys.executable, str(RUN_PIPELINE),
         '--step', 'discover',
         '--output-dir', str(outdir),
         '--compile-commands', cfg['compile_commands'],
         '--compile-commands-tree-root', str(protocol_tree(cfg)),
         '--compile-commands-corpus-root', str(corpus_root(cfg))],
        capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr

    flags = _flags_of(json.loads(
        (outdir / '.f2c_work' / 'manifest.json').read_text()))
    assert set(flags) == {str(a.resolve()), str(b.resolve())}, flags
    assert all(flags.values()), flags
