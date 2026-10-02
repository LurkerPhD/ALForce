"""A corpus's protocol is COMMITTED, gzipped, and expanded on first use.

It is the input the whole flow is reproducible from, and the raw form is
megabytes of repeated absolute paths — measured, 10.8 MB, 12.7 MB and 1.0 MB
compress to 2.5–4% of that.  `Protocol.save` has said "worth committing
gzipped" since it was written, while the flow read the raw file from a
`build_*/` directory that `.gitignore` excludes: a fresh checkout had
neither, and the refusal named a file it was never going to have.

The facts now live in the `.gz` and travel with it.  That is the part that
matters more than the size: the conversion SCOPE (`own_roots`) and the test
registrations are decisions made at onboarding time, and a checkout without
them re-derives nothing — MYSTRAN silently reverts to converting all 3106
units, which is the defect that made TEST 4 fail in the first place.
"""

from __future__ import annotations

import gzip
import json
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


def test_resolve_expands_the_committed_form(tmp_path):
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
    from scripts_v2.build_plan import resolve
    import pytest

    cfg = {'tree_root': str(tmp_path / 'nope'),
           'protocol': str(tmp_path / 'nope' / 'protocol_fortran.json'),
           '_config_dir': tmp_path}
    with pytest.raises(ValueError) as exc:
        resolve(cfg, project_dir=tmp_path)
    assert 'protocol_fortran.json.gz' in str(exc.value)


def test_the_committed_protocols_carry_the_scope(tmp_path):
    """The real corpora, if this checkout has them built."""
    root = Path(__file__).resolve().parents[2]
    for name, expect in (('mystran', ('src_overlay/Source',)),
                         ('lapack', ()),
                         ('nastran', ())):
        packed = root / f'build_{name}' / 'protocol_fortran.json.gz'
        if not packed.is_file():
            continue
        assert tuple(Protocol.load(packed).own_roots) == expect
