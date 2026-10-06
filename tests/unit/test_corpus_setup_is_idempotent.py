"""Making a corpus complete is IDEMPOTENT, and its patches come from the protocol.

`ensure_corpus.py` runs before every corpus build (see
``edd/config.run_setup_if_needed``), so two properties decide whether it is
safe there:

  * a corpus that is already complete costs only ``stat`` calls — nothing is
    re-applied, and no onboarding tool is called (a protocol in this view IS
    the durable record, and re-deriving it would throw away the proof behind
    it);
  * the one-time patches are the PROTOCOL's ``prepare`` list, not a copy kept
    in the script, so the script names no corpus and the patches cannot drift
    from what onboarding established.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_SETUP = (Path(__file__).resolve().parents[2]
          / 'scripts_v2/util/corpus_setup/ensure_corpus.py')


def _setup_module():
    spec = importlib.util.spec_from_file_location('ensure_corpus', _SETUP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _folder_with_protocol(tmp_path: Path, prepare: list) -> Path:
    folder = tmp_path / '012-thing'
    checkout = folder / 'thing'
    checkout.mkdir(parents=True)
    (folder / 'protocol.json').write_text(
        json.dumps({'prepare': prepare}), encoding='utf-8')
    return folder


def test_a_prepare_op_runs_once_then_is_done(tmp_path: Path):
    mod = _setup_module()
    folder = _folder_with_protocol(tmp_path, [{
        'op': 'make_it',
        'check': 'test -f marker',
        'run': 'touch marker',
    }])
    base = folder / 'thing'
    assert mod._apply_prepare(json.loads((folder / 'protocol.json').read_text()),
                              base) == 0
    assert (base / 'marker').is_file(), 'the op did not run'
    mtime = (base / 'marker').stat().st_mtime_ns
    # ...and a SECOND call changes nothing: the op's own check decides.
    assert mod._apply_prepare(json.loads((folder / 'protocol.json').read_text()),
                              base) == 0
    assert (base / 'marker').stat().st_mtime_ns == mtime, \
        'the op ran twice; its check did not make it idempotent'


def test_a_missing_protocol_is_refused_not_guessed(tmp_path: Path, capsys):
    """A corpus never onboarded here has no protocol, and none is invented."""
    mod = _setup_module()
    desc = tmp_path / 'thing.corpus.json'
    desc.write_text(json.dumps({
        'source': 'https://example.invalid/x.git',
        'corpus_folder': 'nonexistent-folder',
        'checkout': 'x',
    }), encoding='utf-8')
    assert mod.main(['--descriptor', str(desc)]) == 1
    assert 'onboarded' in capsys.readouterr().err


def test_no_prepare_list_is_a_noop(tmp_path: Path):
    mod = _setup_module()
    folder = _folder_with_protocol(tmp_path, [])
    assert mod._apply_prepare({'prepare': []}, folder / 'thing') == 0
