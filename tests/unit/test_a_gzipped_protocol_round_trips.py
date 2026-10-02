"""A protocol can ride gzipped and be expanded in place.

Not a policy that the corpus protocols are committed — they are NOT.  They
are per-machine artifacts of onboarding (they embed absolute paths of the
checkout that captured them), so the repo depends on the producer, never on a
stored copy; a local run keeps them under ``build_<corpus>/`` for the flow to
read.  What this pins is the MECHANISM those local files use: ``Protocol.save``
and ``Protocol.load`` accept a ``.gz``, and ``build_plan.resolve`` expands the
gzipped form in place so every reader's path is unchanged.
"""

from __future__ import annotations

import gzip
from pathlib import Path

from scripts_v2.private_protocol import Protocol


def _proto() -> Protocol:
    return Protocol(compilation=[], products=[],
                    tests=[{'name': 't', 'command': ['/bin/true']}],
                    own_roots=('Source',), comment='t')


def test_a_gzipped_protocol_round_trips(tmp_path):
    p = _proto()
    packed = tmp_path / 'protocol_fortran.json.gz'
    p.save(packed)
    back = Protocol.load(packed)
    assert back.own_roots == ('Source',)
    assert [t['name'] for t in back.tests] == ['t']


def test_the_gzipped_form_is_actually_compressed(tmp_path):
    p = _proto()
    plain = tmp_path / 'p.json'
    p.save(plain)
    packed = tmp_path / 'p.json.gz'
    p.save(packed)
    assert gzip.decompress(packed.read_bytes())
    assert packed.stat().st_size <= plain.stat().st_size


def test_resolve_expands_the_gzipped_form(tmp_path):
    """The flow finds the tree through the expanded file, so it must appear."""
    import dataclasses
    from scripts_v2.build_plan import resolve

    build = tmp_path / 'build_x'
    build.mkdir()
    # A protocol with no units and non-empty own_roots is refused by
    # `resolve`, and rightly: it describes a tree with nothing to convert.
    # The scope here is empty, so the manifest is consistent.
    proto = dataclasses.replace(_proto(), compilation=[], products=[],
                                own_roots=(), tests=[])
    proto.save(build / 'protocol_fortran.json.gz')

    cfg = {'tree_root': str(build), 'protocol': str(build / 'protocol_fortran.json'),
           '_config_dir': tmp_path}
    resolve(cfg, project_dir=tmp_path)
    assert (build / 'protocol_fortran.json').is_file()


def test_absent_protocol_names_BOTH_spellings(tmp_path):
    """A refusal that names only the raw path sends the reader after a file
    the checkout was never going to have."""
    import pytest
    from scripts_v2.build_plan import resolve

    cfg = {'tree_root': str(tmp_path / 'nope'),
           'protocol': str(tmp_path / 'nope' / 'protocol_fortran.json'),
           '_config_dir': tmp_path}
    with pytest.raises(ValueError) as exc:
        resolve(cfg, project_dir=tmp_path)
    assert 'protocol_fortran.json.gz' in str(exc.value)
