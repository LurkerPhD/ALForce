"""The protocol goes straight to f2c — no conversion step in between.

f2c needs a compile database.  The protocol IS one (a superset), so handing
it over must work by reading `compilation` and ignoring everything f2c has
no use for.  That is the whole point of the superset shape: there is no
translation from "protocol" to "what the transpiler eats", because the
transpiler eats the protocol.

Today `--compile-commands` takes a path and the front end parses it as a
plain list.  A protocol is an object with a `compilation` array, so the two
shapes must converge on one reader — otherwise "just point f2c at the
protocol" is a special case that can drift from the cc path.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts_v2.compile_facts import CompileFacts, build_compile_facts
from scripts_v2.private_protocol import TREE, CompileEntry, Product, Protocol


def _corpus(tmp_path: Path):
    src = tmp_path / 'source'
    src.mkdir(parents=True, exist_ok=True)
    for n in ('a.f', 'b.f'):
        (src / n).write_text('      subroutine s\n      end\n')
    return src, [src / n for n in ('a.f', 'b.f')]


def _protocol_file(tmp_path: Path, src: Path) -> Path:
    """A protocol describing two units, one of them `-i8`."""
    p = Protocol(
        compilation=[
            CompileEntry(directory=str(src),
                         command=f'gfortran -fdefault-integer-8 -c {src}/a.f'
                                 f' -o a.o',
                         file=str(src / 'a.f'), output=f'{TREE}/a.o',
                         stem='source/a', variant='fortran',
                         provides=('m_a',)),
            CompileEntry(directory=str(src),
                         command=f'gfortran -c {src}/b.f -o b.o',
                         file=str(src / 'b.f'), output=f'{TREE}/b.o',
                         stem='source/b', variant='fortran', uses=('m_a',)),
        ],
        products=[Product(output=f'{TREE}/bin/x', kind='exe',
                          objects=('source/a', 'source/b'))],
        comment='a corpus',
    )
    path = tmp_path / 'p_fortran.json'
    p.save(path)
    return path


# ── the protocol is accepted where a database is ──────────────

def test_the_facts_can_be_built_from_a_protocol_file(tmp_path):
    """The one thing the goal asks for: point f2c at the protocol."""
    src, sources = _corpus(tmp_path)
    facts = build_compile_facts(sources, cc_path=_protocol_file(tmp_path, src))
    assert isinstance(facts, CompileFacts)
    assert facts.for_file(src / 'a.f').int_width == 8
    assert facts.for_file(src / 'b.f').int_width == 4


def test_the_protocol_and_a_plain_database_give_the_same_facts(tmp_path):
    """A superset must not read differently from its own projection.

    If it did, the two ways in would drift and the extra fields would be
    load-bearing for the TRANSPILER, which is exactly what they must not be.
    """
    src, sources = _corpus(tmp_path)
    proto = _protocol_file(tmp_path, src)
    cc = tmp_path / 'cc.json'
    cc.write_text(json.dumps(Protocol.load(proto).to_compile_commands()))

    from_proto = build_compile_facts(sources, cc_path=proto)
    from_cc = build_compile_facts(sources, cc_path=cc)
    for s in sources:
        assert from_proto.for_file(s).as_dict() == \
            from_cc.for_file(s).as_dict(), f'{s.name} differs by input shape'


def test_a_protocols_extra_fields_do_not_change_what_f2c_converts(tmp_path):
    """`provides`/`uses`/`products` are for the flow, not for the transpiler."""
    src, sources = _corpus(tmp_path)
    facts = build_compile_facts(sources, cc_path=_protocol_file(tmp_path, src))
    # The project's other fields survive the trip, unchanged.
    assert facts.for_file(src / 'a.f').int_width == 8
    assert facts.provenance == 'compile-commands'


def test_the_weak_form_still_narrows_nothing(tmp_path):
    """A protocol with no stems cannot say which files are in the build."""
    src, sources = _corpus(tmp_path)
    path = tmp_path / 'weak.json'
    path.write_text(json.dumps([
        {'directory': str(src), 'command': f'gfortran -c {src}/a.f',
         'file': str(src / 'a.f'), 'output': 'a.o'},
    ]))
    facts = build_compile_facts(sources, cc_path=path)
    assert len(facts.entries) == len(sources)


def test_an_unreadable_protocol_is_reported_not_ignored(tmp_path):
    """A file that is neither shape must not silently become "no facts"."""
    src, sources = _corpus(tmp_path)
    bad = tmp_path / 'bad.json'
    bad.write_text(json.dumps({'protocol_version': 999, 'compilation': []}))
    with pytest.raises(Exception):
        build_compile_facts(sources, cc_path=bad)
