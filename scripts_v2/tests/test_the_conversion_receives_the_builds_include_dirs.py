"""The include dirs the corpus's BUILD compiles with reach the CONVERSION.

A generated header is the shape that separates them.  arpack-ng's
``SRC/icb*.F90`` are ``#include "arpackicb.h"``, and ``arpackicb.h`` does not
exist in the corpus checkout at all — the corpus's own build GENERATES it
into ``${TREE}/build`` and compiles those sources with ``-I${TREE}/build``.
The only place that directory is written down is the protocol's per-file
compile command.

The conversion command was built from the config's own ``include_dirs`` key
alone, so it received no ``-I`` at all for such a corpus: the preprocessor
could not resolve the ``#include``, the raw directive survived into the
parser, and every one of those sources fell back to a stub header instead of
a ``.cpp`` (measured on 018-arpack-ng: 8 of 99 sources, the whole ``icb*``
ISO_C_BINDING layer — the layer whose missing ``.cpp`` is what makes the C
tests' ``dnaupd_c`` fail to link).

The authority is ``cfg['file_flags']``: the per-file ``FileCompileFlags``
``scripts_v2.build_plan.resolve`` assembles from the protocol once
(``scripts_v2.compile_facts``), already parsed and already resolved to
absolute paths.  Re-parsing the protocol here would be a second reader of a
fact that already has one.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]
                       / '.github' / 'skills' / 'convert' / 'scripts'))

from edd import config as edd_config  # noqa: E402
import convert_project  # noqa: E402


# ── the shape: a build that generates a header the source #includes ──────

def _corpus(tmp_path: Path) -> tuple[Path, Path, Path]:
    """(config_path, build_header_dir, source).

    The corpus's own build tree holds a header the source needs and the
    checkout does not have — the arpack-ng shape, with the header dir a path
    the config never states.
    """
    corpus = tmp_path / 'corpus'
    build = tmp_path / 'build_x'
    (corpus / 'SRC').mkdir(parents=True)
    (build / 'gen').mkdir(parents=True)
    (build / 'gen' / 'cb.h').write_text('! generated\n')
    src = corpus / 'SRC' / 'icb.F90'
    src.write_text('#include "cb.h"\n      SUBROUTINE ICB\n      END\n')
    cfg_path = tmp_path / 'f2c_x.json'
    cfg_path.write_text(json.dumps({
        'tree_root': str(build),
        'protocol': str(tmp_path / 'protocol.json'),
        'corpus_root': str(corpus),
        'target_dir': str(build),
    }))
    (tmp_path / 'protocol.json').write_text(json.dumps({
        'protocol_version': 1,
        'comment': 'test fixture',
        'compile_commands': [{
            'directory': '${TREE}/gen',
            'command': (f'gfortran -I${{CORPUS}}/SRC -I${{TREE}}/gen '
                        f'-c {src} -o a.o'),
            'file': '${CORPUS}/SRC/icb.F90',
            'output': 'a.o',
            'stem': 'SRC/icb',
            'variant': 'fortran',
        }],
        'products': [],
    }))
    return cfg_path, build / 'gen', src


def _resolved(tmp_path: Path):
    cfg_path, gen, src = _corpus(tmp_path)
    cfg = edd_config.load_config(cfg_path)
    assert cfg['sources'] == [src.resolve()], cfg['sources']
    return cfg, gen, src


def _command_of(monkeypatch, cfg, sources, outdir: Path) -> list[str]:
    """The command ``run_pipeline`` would run, without running it."""
    seen: dict = {}

    def _capture(cmd, logf, timeout):
        seen['cmd'] = list(cmd)
        return 0

    monkeypatch.setattr(convert_project, '_stream_subprocess', _capture)
    convert_project.run_pipeline(list(sources), outdir, cfg)
    return seen['cmd']


def _include_dirs(cmd: list[str]) -> list[str]:
    return [cmd[i + 1] for i, a in enumerate(cmd[:-1])
            if a == '--include-dir']


# ── the assertions ───────────────────────────────────────────────────────

def test_the_protocols_include_dirs_reach_the_conversion(tmp_path, monkeypatch):
    cfg, gen, src = _resolved(tmp_path)
    cmd = _command_of(monkeypatch, cfg, [src], tmp_path / 'out' / 'cpp')
    got = _include_dirs(cmd)
    assert str(gen) in got, (
        f'the build generates its header in {gen} and compiles with -I on it; '
        f'the conversion got {got!r}')


def test_the_corpus_anchored_include_dir_resolves_too(tmp_path, monkeypatch):
    cfg, _gen, src = _resolved(tmp_path)
    cmd = _command_of(monkeypatch, cfg, [src], tmp_path / 'out' / 'cpp')
    got = _include_dirs(cmd)
    expected = str(tmp_path / 'corpus' / 'SRC')
    assert expected in got, (
        f'the protocol spells ${{CORPUS}}/SRC and the config says what that '
        f'is; the conversion got {got!r}')


def test_a_declared_include_dir_is_still_passed(tmp_path, monkeypatch):
    """A corpus that declares its own dirs keeps them — the plan's list is
    ADDED to the config's, not a replacement for it."""
    cfg, _gen, src = _resolved(tmp_path)
    (tmp_path / 'extra').mkdir()
    cfg['include_dirs'] = [str(tmp_path / 'extra')]
    cmd = _command_of(monkeypatch, cfg, [src], tmp_path / 'out' / 'cpp')
    assert str(tmp_path / 'extra') in _include_dirs(cmd)


def test_one_dir_is_passed_once(tmp_path, monkeypatch):
    """Two sources sharing a dir must not spell it twice: the list is the
    union of what the converted set needs."""
    cfg, gen, src = _resolved(tmp_path)
    second = tmp_path / 'corpus' / 'SRC' / 'other.F90'
    second.write_text('#include "cb.h"\n      SUBROUTINE OTHER\n      END\n')
    cfg['sources'] = list(cfg['sources']) + [second]
    cfg['file_flags'][str(second.resolve())] = \
        cfg['file_flags'][str(src.resolve())]
    cmd = _command_of(monkeypatch, cfg, [src, second], tmp_path / 'out' / 'cpp')
    assert _include_dirs(cmd).count(str(gen)) == 1
