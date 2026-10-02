"""The private protocol: a compile database that also knows how to link.

f2c needs one thing from a build — the compile database.  The FLOW needs
more: which sources exist, which of them provide a Fortran module and which
use one, what the link products are and what goes into them, and which
build-time files have to be generated before anything can compile.  None of
that is in the cc format, and none of it can be recovered from it.

So the format is the compile database as a SUPERSET rather than a second
file describing the same build: a consumer that only understands cc reads
the four standard fields and ignores the rest
(`CompileEntry.as_compile_command`), and f2c reads `compilation` directly.

The concept that makes the flow side work is the EXTENSION-INDEPENDENT
stem.  Flipping a unit between its Fortran and C++ forms must keep it the
same link member — `isamax.f` and `isamax.cpp` are one unit — and a key
carrying the extension cannot express that: after the flip the link line
would name a member nobody builds.

    ``${TREE}`` is a reserved spelling for "the tree this protocol was
    built in", and a literal ``$`` is written ``$$``.  A protocol that
    moves between trees must re-root, and the source paths of a real build
    are absolute.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts_v2.private_protocol import (
    TREE, CompileEntry, Product, Protocol, ProtocolError, canonical_stem,
    capture_tree, escape_tree, expand_tree,
)


def _entry(file: str, stem: str, **kw) -> CompileEntry:
    return CompileEntry(
        directory=kw.pop('directory', f'{TREE}'),
        command=kw.pop('command', f'gfortran -c {file} -o {stem}.o'),
        file=file, output=kw.pop('output', f'{TREE}/{stem}.o'),
        stem=stem, variant=kw.pop('variant', 'fortran'), **kw)


# ── the cc half ───────────────────────────────────────────────

def test_a_consumer_that_only_knows_cc_reads_the_four_fields(tmp_path):
    """The superset promise: the projection is a valid cc entry."""
    e = _entry('/corpus/src/a.f', 'src/a', provides=('mod_a',))
    proj = e.as_compile_command()
    assert set(proj) == {'directory', 'command', 'file', 'output'}
    assert proj['file'] == '/corpus/src/a.f'


def test_the_whole_protocol_projects_to_a_compile_database(tmp_path):
    p = Protocol(compilation=[_entry('/c/a.f', 'a'), _entry('/c/b.f', 'b')])
    cc = p.to_compile_commands()
    assert len(cc) == 2
    for entry in cc:
        assert set(entry) == {'directory', 'command', 'file', 'output'}


def test_a_bare_compile_database_is_a_legal_weak_protocol(tmp_path):
    """cc itself is the weak form: the compile half is exact, links are not.

    A consumer that needs the products must fail loudly rather than invent a
    link line, so the weak form leaves them empty instead of guessing.
    """
    p = Protocol.from_json([
        {'directory': '/c', 'command': 'gfortran -c a.f', 'file': '/c/a.f',
         'output': 'a.o'},
    ])
    assert len(p.compilation) == 1
    assert p.products == []


def test_the_weak_form_cannot_invent_a_stem_and_says_so(tmp_path):
    """No stem means no identity, and the entries must not pretend to one."""
    p = Protocol.from_json([
        {'directory': '/c', 'command': 'gfortran -c a.f', 'file': '/c/a.f',
         'output': 'a.o'},
    ])
    assert p.compilation[0].stem == ''


# ── the stem identity: what makes a flip possible ─────────────

def test_the_stem_ignores_the_extension_so_a_flip_keeps_one_member(tmp_path):
    """This is the property the whole switch mechanism rests on."""
    assert canonical_stem('SRC/isamax.f') == 'SRC/isamax'
    assert canonical_stem('SRC/isamax.cpp') == 'SRC/isamax'
    assert canonical_stem('SRC/isamax.F90') == 'SRC/isamax'
    assert canonical_stem('SRC/isamax') == 'SRC/isamax'


def test_the_stem_keeps_its_case_because_the_build_does(tmp_path):
    """Fortran is case-insensitive to the compiler, object naming is not."""
    assert canonical_stem('Source/ARPACK/INFO_MSG.f90') == \
        'Source/ARPACK/INFO_MSG'


def test_a_dotted_directory_is_not_mistaken_for_an_extension(tmp_path):
    """Only a trailing extension comes off — the path itself is kept."""
    assert canonical_stem('a.b/c.isamax.f') == 'a.b/c.isamax'


# ── ${TREE}: the protocol has to be movable ───────────────────

def test_the_tree_placeholder_round_trips(tmp_path):
    assert expand_tree(f'{TREE}/lib/x.a', '/build') == '/build/lib/x.a'
    assert capture_tree('/build/lib/x.a', '/build') == f'{TREE}/lib/x.a'


def test_a_literal_dollar_is_escaped_so_the_placeholder_stays_unambiguous(tmp_path):
    """`$` is reserved: a bare one is a malformed placeholder, not a path."""
    text = escape_tree('/odd/$dir')
    assert expand_tree(text, '/x') == '/odd/$dir', (
        'an escaped dollar must survive expansion')


def test_a_bare_dollar_in_a_protocol_is_reported_not_guessed(tmp_path):
    """It is indistinguishable from a malformed placeholder.

    Reported through `problems()` rather than raised: a caller diagnosing an
    onboarding run wants every gap at once, not the first one.
    """
    p = Protocol(compilation=[_entry('/c/a.f', 'a', output='$BAD/a.o')])
    assert any('bare' in x for x in p.problems())


# ── the flow half: what cc cannot express ─────────────────────

def test_the_protocol_carries_the_link_products(tmp_path):
    p = Protocol(
        compilation=[_entry('/c/a.f', 'a')],
        products=[Product(output=f'{TREE}/lib/libx.a', kind='archive',
                          members=('a', 'b')),
                  Product(output=f'{TREE}/bin/x', kind='exe',
                          objects=('main',), libs=(f'{TREE}/lib/libx.a',),
                          driver='c++')])
    assert [x.kind for x in p.products] == ['archive', 'exe']
    exe = p.products[1]
    assert exe.libs == (f'{TREE}/lib/libx.a',)
    assert exe.driver == 'c++'


def test_the_products_members_are_stems_so_a_flip_follows(tmp_path):
    """Members are identities, not file names: the link line follows the state.

    A member spelled `isamax.f.o` would pin the link line to the Fortran
    form and a converted unit would drop out of the archive.
    """
    prod = Product(output=f'{TREE}/lib/libx.a', kind='archive',
                   members=('a', 'b'))
    for m in prod.members:
        assert not m.endswith(('.o', '.f', '.cpp')), (
            f'member {m!r} carries an extension, so it cannot follow a flip')


def test_the_protocol_carries_build_time_generated_inputs(tmp_path):
    """A source nothing generates is a build that cannot start."""
    p = Protocol(
        compilation=[_entry('/c/a.f', 'a')],
        generated_inputs=[{'output': f'{TREE}/gen/x.f90',
                           'command': 'python3 mk.py'}])
    assert p.generated_inputs[0]['output'].endswith('gen/x.f90')


def test_a_generated_input_without_a_rule_is_a_problem(tmp_path):
    """Reported, not raised: an onboarding run wants every gap at once."""
    p = Protocol(compilation=[_entry('/c/a.f', 'a')],
                 generated_inputs=[{'output': f'{TREE}/gen/x.f90'}])
    assert any('command' in x for x in p.problems())


# ── validation ────────────────────────────────────────────────

def test_a_stem_declared_twice_in_the_same_variant_is_a_problem(tmp_path):
    p = Protocol(compilation=[_entry('/c/a.f', 'a'), _entry('/d/a.f', 'a')])
    assert any('twice' in x or 'duplicate' in x for x in p.problems())


def test_a_product_consuming_an_uncompiled_stem_is_a_problem(tmp_path):
    """The most confusing failure to hit from scratch, so it is named here."""
    p = Protocol(compilation=[_entry('/c/a.f', 'a')],
                 products=[Product(output=f'{TREE}/bin/x', kind='exe',
                                   objects=('main', 'a'))])
    assert any('main' in x for x in p.problems())


def test_a_healthy_protocol_reports_nothing(tmp_path):
    p = Protocol(
        compilation=[_entry('/c/a.f', 'a', provides=('m',)),
                     _entry('/c/b.f', 'b', uses=('m',))],
        products=[Product(output=f'{TREE}/bin/x', kind='exe',
                          objects=('a', 'b'))])
    assert p.problems() == []


# ── it travels ────────────────────────────────────────────────

def test_a_protocol_survives_a_json_round_trip(tmp_path):
    p = Protocol(
        compilation=[_entry('/c/a.f', 'a', provides=('m',), uses=('n',))],
        products=[Product(output=f'{TREE}/bin/x', kind='exe', objects=('a',))],
        comment='a corpus')
    path = tmp_path / 'p.json'
    p.save(path)
    back = Protocol.load(path)
    assert back.compilation[0].provides == ('m',)
    assert back.compilation[0].uses == ('n',)
    assert back.products[0].kind == 'exe'
    assert back.comment == 'a corpus'


def test_a_protocol_version_this_code_cannot_read_is_refused(tmp_path):
    with pytest.raises(ProtocolError):
        Protocol.from_json({'protocol_version': 999, 'compilation': []})


def test_a_protocol_with_no_compilation_section_is_refused(tmp_path):
    with pytest.raises(ProtocolError):
        Protocol.from_json({'protocol_version': 1})


def test_the_placeholder_check_skips_escape_pairs(tmp_path):
    """A regex cannot skip `$$`, so the check scans character by character.

    On `a$$b` a pattern matching `$` would examine the SECOND dollar (the
    one followed by `b`) and reject a perfectly legal spelling.
    """
    from scripts_v2.private_protocol import check_tree_invariant
    assert check_tree_invariant('a$$b') is None
    assert check_tree_invariant(f'{TREE}/x') is None
    assert check_tree_invariant('a$b') is not None


def test_the_ARGUMENTS_spelling_of_a_command_is_accepted(tmp_path):
    """A compile database may spell the command line as a vector.

    That is the standard format's other legal spelling, and a protocol is
    its superset — so refusing it makes the reader reject a file it claims
    to describe.  Measured: `resolve()` reading the protocol through
    `Protocol.load` refused `gap_compile_commands_per_file`'s checked-in
    protocol, and four configurations of the smallest test in the suite
    went from passing to dead.

    The vector is KEPT as a vector rather than joined on the way in: an
    argument containing a space is one argument here and two after a join.
    """
    from scripts_v2.private_protocol import CompileEntry

    entry = CompileEntry.from_json({
        'directory': '/tmp', 'file': '/tmp/a.f90', 'output': '/tmp/a.o',
        'arguments': ['gfortran', '-c', '/tmp/a.f90', '-o', '/tmp/a.o'],
        'stem': 'a', 'variant': 'fortran'})
    assert entry.command == ''
    assert entry.arguments[0] == 'gfortran'
    assert entry.command_line() == 'gfortran -c /tmp/a.f90 -o /tmp/a.o'

    # An argument with a space stays ONE argument through a round trip.
    spaced = CompileEntry.from_json({
        'directory': '/tmp', 'file': '/tmp/a.f90',
        'arguments': ['gfortran', '-I/tmp/a b', '-c', '/tmp/a.f90']})
    assert spaced.to_json()['arguments'][1] == '-I/tmp/a b'

    back = CompileEntry.from_json(spaced.to_json())
    assert back.arguments == spaced.arguments


def test_an_entry_with_neither_command_nor_arguments_is_refused():
    from scripts_v2.private_protocol import CompileEntry
    with pytest.raises(ProtocolError):
        CompileEntry.from_json({'directory': '/tmp', 'file': '/tmp/a.f90'})
