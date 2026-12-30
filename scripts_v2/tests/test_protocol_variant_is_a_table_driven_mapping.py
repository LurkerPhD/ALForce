"""The flow's half of the protocol: pure Fortran in, pure C++ out.

The onboard skill produces ONE protocol, the pure-Fortran one — it reads
the corpus's own build and reports what that build does.  The C++ half is
not a fact about the corpus at all: it is the same build with a different
driver, and the flow derives it.

Deriving it is a DATA transformation, so the mapping is DATA:

* which C++ driver a Fortran driver maps to (`gfortran` -> `g++`, or
  `gfortran` -> `clang++`), which of the corpus's flags that driver
  understands, which it does not, and what the generated code needs — a
  table, one per pair, because the pair is the key;
* where the converted sources live, which runtime they include, where
  objects go — deployment facts, which the protocol cannot carry and no
  table can invent.

Two things this file exists to pin down:

**The tables are the authority, and they are enumerable.**  A driver's
mapping is fixed and documented, so a second driver pair is a second FILE,
not a second branch.  A caller that can reach only the pair hard-coded in
the code has a mapping it cannot inspect, correct, or extend.

**A state table of all-PASS must be reachable.**  Measured on the real
corpus: a captured protocol carries one entry per stem, all `fortran`, so
`select()` reports every stem as `missing` and builds them all as Fortran
no matter what the state says.  Deriving the C++ side is what makes the
state table mean anything — that is asserted here, because it is the whole
point of the mapping.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import pytest

from alcorpora.private_protocol import TREE, CompileEntry, Product, Protocol

DRIVERS = ('gfortran', 'g++', 'clang++')


def _table_dir() -> Path:
    return Path(__file__).resolve().parents[2] / 'scripts_v2' / 'data' / 'driver_map'


@pytest.fixture()
def fortran_protocol(tmp_path: Path) -> Protocol:
    """A pure-Fortran protocol: five units, an archive, an executable.

    Shaped like what the skill actually produces — one entry per stem, all
    `fortran`, carrying the corpus's own flags and, on the preprocess edge,
    the defines CMake's Fortran scan would have passed.
    """
    src = tmp_path / 'tree' / 'src'
    src.mkdir(parents=True)
    for n in ('main.f', 'alpha.f', 'beta.f', 'gamma.f', 'delta.f'):
        (src / n).write_text('      subroutine s\n      end\n')

    def unit(stem: str, extra: str = '', defines: str = '') -> CompileEntry:
        return CompileEntry(
            directory=f'{TREE}', 
            command=shlex.join([
                'gfortran', '-c', f'src/{stem}.f', '-o', f'{TREE}/obj/{stem}.f.o',
                '-I/tree/include', '-J/tree/mod', '-O2', '-g', '-fPIC',
                '-fno-automatic', '-fno-range-check', '-J', '/tree/mod',
                *shlex.split(extra),
            ]),
            file=f'{TREE}/src/{stem}.f',
            output=f'{TREE}/obj/{stem}.f.o',
            stem=f'src/{stem}',
            provides=(f'{stem}_mod',),
            uses=(),
            language='fortran',
            preprocess=shlex.join(['gfortran', '-E', '-cpp', '-DNDEBUG',
                                   *shlex.split(defines), f'src/{stem}.f']),
        )

    return Protocol(
        compilation=[unit('main'), unit('alpha', '-DFEATURE=2'),
                     unit('beta'), unit('gamma'), unit('delta')],
        products=[
            Product(output=f'{TREE}/lib/libcore.a', kind='archive',
                    driver='ar',
                    stems=('src/alpha', 'src/beta', 'src/gamma',
                           'src/delta')),
            Product(output=f'{TREE}/bin/main', kind='exe', driver='gfortran',
                    stems=('src/main',),
                    libs=(f'{TREE}/lib/libcore.a', '-lm')),
        ],
        generated_inputs=[{'output': f'{TREE}/src/delta.f',
                           'command': 'gen.sh > src/delta.f',
                           'depends': []}],
        comment='captured from a test build',
    )


@pytest.fixture()
def deployment(tmp_path: Path):
    from scripts_v2.protocol_variant import Deployment
    return Deployment(
        tree=tmp_path / 'tree',
        cpp_root=f'{TREE}/cpp',
        runtime_include=str(Path(__file__).resolve().parents[2] / 'src' / 'alforce'),
        policy_flags=('-O2', '-g', '-fPIC', '-DNDEBUG'),
    )


@pytest.fixture()
def mapping(fortran_protocol, deployment):
    from scripts_v2.protocol_variant import to_cpp
    return to_cpp(fortran_protocol, 'gfortran->g++', deployment)


# ── the tables ────────────────────────────────────────────────

def test_every_driver_pair_is_a_file_not_a_branch():
    """The mapping lives in a table, and there is more than one of them.

    A single hard-coded pair is a mapping nobody can inspect, correct, or
    extend — and the second pair is the one that proves the first was a
    general mechanism rather than one compiler's habit wearing a general
    name.
    """
    from scripts_v2.protocol_variant import available_maps
    names = available_maps()
    assert 'gfortran->g++' in names
    assert 'gfortran->clang++' in names
    assert len(names) >= 4


def test_the_mappings_are_the_cross_product_of_two_driver_sets():
    """N source drivers x M targets is N*M FILES, not N*M hand-written lists.

    A pair conflates two independent facts, and that is what makes a
    hard-coded pair wrong the moment a third driver appears.  `keep` is the
    TARGET's (does the compiler receiving the flag understand it?); `drop`
    is the SOURCE's (is the flag the Fortran side's?).  Split, a new driver
    costs one list.
    """
    from scripts_v2.protocol_variant import available_maps, driver_family
    names = set(available_maps())
    sources = {'gfortran', 'ifort'}
    targets = {'g++', 'clang++', 'icpc'}
    for s in sources:
        for t in targets:
            assert f'{s}->{t}' in names, f'{s}->{t} is missing'
    # And the two halves really do come from the two sides.
    assert '-assume' in driver_family('ifort')['drop']
    assert '-assume' not in driver_family('gfortran')['drop']
    assert '-fno-tree-' in driver_family('g++')['keep']
    assert '-fno-tree-' not in driver_family('icpc')['keep']


def test_ifort_maps_to_icpc():
    """The pair the three corpora's second compiler needs."""
    from scripts_v2.protocol_variant import Deployment, to_cpp
    import tempfile
    proto = Protocol(compilation=[CompileEntry(
        directory=TREE,
        command='ifort -c src/a.f -O2 -assume byterecl -module mod '
                '-integer-size 64 -real-size 64 -fpp -o a.o',
        file=f'{TREE}/src/a.f', output=f'{TREE}/a.o', stem='src/a',
        language='fortran')])
    with tempfile.TemporaryDirectory() as d:
        dep = Deployment(tree=Path(d), cpp_root=f'{TREE}/cpp',
                         runtime_include=d)
        m = to_cpp(proto, 'ifort->icpc', dep)
    argv = shlex.split(m.protocol.compilation[0].command)
    assert argv[0] == 'icpc'
    assert '-O2' in argv
    # ifort's own vocabulary is dropped, and the module dir goes with its
    # OPERAND — a bare `mod` among the inputs is read as a source file.
    for gone in ('-assume', '-integer-size', '-real-size', '-fpp', '-module'):
        assert gone not in argv, f'{gone} reached the C++ command'
    assert 'byterecl' not in argv and 'mod' not in argv
    assert '-DF2C_ABI_IFORT' in argv


def test_each_table_declares_the_pair_it_maps():
    """A pair file names its own `from`/`to`, and both sides are declared."""
    tables = sorted((_table_dir() / 'pairs').glob('*.json'))
    # A glob over a directory that is not there returns nothing, and a loop
    # over nothing asserts nothing — so the count is asserted FIRST.  Without
    # this the check passes on an empty or missing table directory.
    assert len(tables) >= 2, f'no mapping tables under {_table_dir()}'
    for path in tables:
        d = json.loads(path.read_text(encoding='utf-8'))
        assert d['from'], f'{path.name}: no `from`'
        assert d['to'], f'{path.name}: no `to`'
        assert f"{d['from']}->{d['to']}" in _table_names()
        # `keep`/`drop` are what the rewrite consults, so a table without
        # them is a table that silently drops or keeps everything.
        # And a driver table exists for BOTH sides.  A pair naming a driver
        # nobody described is a pair whose flag vocabulary is unknown, and
        # the failure would land as a mis-classified flag, far away.
        drivers = _table_dir() / 'drivers'
        assert (drivers / f"{d['from']}.json").is_file(), d['from']
        assert (drivers / f"{d['to']}.json").is_file(), d['to']


def _table_names():
    from scripts_v2.protocol_variant import available_maps
    return available_maps()


def test_the_table_is_what_decides_the_driver(tmp_path):
    """Two tables over ONE protocol give two different drivers.

    This is the assertion a hard-coded pair cannot satisfy: it is the
    `to` field of the table that reaches the emitted command.
    """
    from scripts_v2.protocol_variant import Deployment, to_cpp
    src = tmp_path / 't' / 'src'
    src.mkdir(parents=True)
    proto = Protocol(compilation=[CompileEntry(
        directory=f'{TREE}', command='gfortran -c src/a.f -O2',
        file=f'{TREE}/src/a.f', output=f'{TREE}/a.o', stem='src/a',
        language='fortran')])
    dep = Deployment(tree=tmp_path / 't', cpp_root=f'{TREE}/cpp',
                     runtime_include=str(tmp_path))
    gnu = to_cpp(proto, 'gfortran->g++', dep).protocol
    clang = to_cpp(proto, 'gfortran->clang++', dep).protocol
    assert shlex.split(gnu.compilation[0].command)[0] == 'g++'
    assert shlex.split(clang.compilation[0].command)[0] == 'clang++'
    assert gnu.compilation[0].command != clang.compilation[0].command


def test_an_unknown_pair_is_refused_by_name(deployment, fortran_protocol):
    """Not a default, not a guess: an unknown pair names what is known."""
    from scripts_v2.protocol_variant import to_cpp
    with pytest.raises(Exception) as exc:
        to_cpp(fortran_protocol, 'gfortran->msvc', deployment)
    msg = str(exc.value)
    assert 'msvc' in msg
    assert 'gfortran->g++' in msg        # the known set is IN the message


# ── the mapping ───────────────────────────────────────────────

def test_the_result_is_pure_cpp(mapping):
    """Every entry is the C++ side; the Fortran remnants are gone.

    `select()` chooses between two FORMS of a stem.  A result that still
    carried a `fortran` entry would not be the other form — it would be a
    second Fortran protocol, and the flip would have nothing to pick.
    """
    assert mapping.protocol.compilation, 'derived nothing'
    for e in mapping.protocol.compilation:
        assert e.language == 'cpp', f'{e.stem}: variant {e.language!r}'
        assert not e.preprocess, ('a converted unit has no Fortran scan; its '
                                  'defines must be spelled into the command')
        assert not e.provides and not e.uses


def test_the_forms_share_a_stem_so_a_state_can_switch_between_them(
        fortran_protocol, mapping):
    """The two protocols pair up stem for stem — that is what a flip needs."""
    from scripts_v2.edd.flip import variants_of
    assert (set(variants_of(mapping.protocol))
            == set(variants_of(fortran_protocol)))


def test_products_keep_their_members_as_stems(fortran_protocol, mapping):
    """Members stay STEMS: the link line must follow the state.

    Pinned to `alpha.f.o` the archive would lose the converted unit and the
    executable would die on an undefined reference.
    """
    a = {p.output: p for p in fortran_protocol.products}
    b = {p.output: p for p in mapping.protocol.products}
    assert set(a) == set(b)
    for out, prod in a.items():
        assert b[out].stems == prod.stems
        assert b[out].kind == prod.kind
    exe = [p for p in mapping.protocol.products if p.kind == 'exe'][0]
    assert exe.driver == 'g++'


def test_generated_inputs_survive_unchanged_in_substance(fortran_protocol,
                                                        mapping):
    """A generated source is a Fortran source; converting does not remove it."""
    assert (mapping.protocol.generated_inputs
            == fortran_protocol.generated_inputs)


def test_the_converted_source_is_placed_by_the_deployment_rule(
        mapping, deployment):
    """Placement is a deployment fact, applied through the pipeline's rule."""
    files = [e.file for e in mapping.protocol.compilation]
    assert files, 'no units'
    for f in files:
        assert f.startswith(f'{TREE}/cpp/'), f
        assert f.endswith('.cpp')


def test_the_corpus_policy_survives_and_the_fortran_only_flags_do_not(mapping):
    """`-O2 -g -fPIC` are the corpus's; `-fno-automatic` cannot compile as C++.

    Both halves are load-bearing.  Dropping the policy silently builds a
    different program than the corpus asked for; FORWARDING the Fortran-only
    flags is what the table's `drop` set exists to prevent — a C++ driver
    reads `-fno-automatic` as an error, or worse, ignores it while the
    generated code assumed the Fortran semantics.
    """
    cmd = mapping.protocol.compilation[0].command
    argv = shlex.split(cmd)
    assert '-O2' in argv and '-g' in argv and '-fPIC' in argv
    for gone in ('-fno-automatic', '-fno-range-check', '-J', '-J/tree/mod'):
        assert gone not in argv, f'{gone} reached the C++ command'
    # And the module directory's OPERAND must not be left behind as a bare
    # path — a stray `/tree/mod` among the inputs is read as a source file.
    assert '/tree/mod' not in argv


def test_a_dropped_flag_is_reported_not_swallowed(mapping):
    """What could not be carried is NAMED, so the caller can judge it."""
    assert any('fno-automatic' in d for d in mapping.dropped), mapping.dropped


def test_the_generated_code_gets_what_it_requires(mapping, deployment):
    """The mandatory set: the standard, the ABI, the runtime, the macros."""
    argv = shlex.split(mapping.protocol.compilation[0].command)
    assert '-std=c++17' in argv
    assert '-fno-strict-aliasing' not in argv
    assert f'-I{deployment.runtime_include}' in argv
    assert f'-I{deployment.cpp_root}' in argv
    assert '-DF2C_ABI_GFORTRAN' in argv


def test_explicit_upstream_no_strict_aliasing_is_preserved(tmp_path):
    """Retiring ALForce's injected guardrail still respects explicit upstream flags."""
    from scripts_v2.protocol_variant import Deployment, to_cpp
    dep = Deployment(tree=tmp_path / 't', cpp_root=f'{TREE}/cpp',
                     runtime_include=str(tmp_path))
    proto = Protocol(compilation=[CompileEntry(
        directory=f'{TREE}',
        command='gfortran -O2 -fno-strict-aliasing -c src/a.f',
        file=f'{TREE}/src/a.f', output=f'{TREE}/a.o', stem='src/a',
        language='fortran')])
    argv = shlex.split(to_cpp(proto, 'gfortran->g++', dep).protocol
                       .compilation[0].command)
    assert '-fno-strict-aliasing' in argv


def test_the_mandatory_flags_come_last_so_a_corpus_cannot_override_them(
        fortran_protocol, tmp_path):
    """Order is load-bearing: last wins on a compiler command line.

    A corpus whose policy says `-std=c++11` must not be able to select a
    standard the runtime does not compile under.
    """
    from scripts_v2.protocol_variant import Deployment, to_cpp
    dep = Deployment(tree=tmp_path / 't', cpp_root=f'{TREE}/cpp',
                     runtime_include=str(tmp_path),
                     policy_flags=('-std=c++11',))
    proto = Protocol(compilation=[CompileEntry(
        directory=f'{TREE}', command='gfortran -c src/a.f',
        file=f'{TREE}/src/a.f', output=f'{TREE}/a.o', stem='src/a',
        language='fortran')])
    argv = shlex.split(to_cpp(proto, 'gfortran->g++', dep).protocol
                       .compilation[0].command)
    assert argv.index('-std=c++11') < argv.index('-std=c++17')


def test_a_definition_from_the_preprocess_edge_reaches_the_cpp_command(
        fortran_protocol, mapping):
    """CMake's DEFINES live on the preprocess edge only.

    A converted unit has no Fortran scan in front of it, so a define stated
    there has to be spelled into the C++ command or the generated code sees
    a different program than the Fortran it replaced.
    """
    argv = shlex.split(mapping.protocol.compilation[0].command)
    assert '-DNDEBUG' in argv


def test_a_macro_the_preprocess_undefines_is_not_merged_back(tmp_path):
    """`-U` cancels `-D`; a merge that ignored that would reverse the decision."""
    from scripts_v2.protocol_variant import Deployment, to_cpp
    proto = Protocol(compilation=[CompileEntry(
        directory=f'{TREE}', command='gfortran -c src/a.f -DNDEBUG -UFOO',
        file=f'{TREE}/src/a.f', output=f'{TREE}/a.o', stem='src/a',
        language='fortran',
        preprocess='gfortran -E -DFOO=1 src/a.f')])
    dep = Deployment(tree=tmp_path / 't', cpp_root=f'{TREE}/cpp',
                     runtime_include=str(tmp_path))
    argv = shlex.split(to_cpp(proto, 'gfortran->g++', dep).protocol
                       .compilation[0].command)
    assert '-DFOO=1' not in argv and '-DFOO' not in argv


def test_an_object_is_named_by_the_declared_rule_not_a_convention(tmp_path):
    """The object namespace is the build system's; the rule is DECLARED.

    The two forms of a stem must not collide, or flipping one deletes or
    clobbers the other side's object.
    """
    from scripts_v2.protocol_variant import Deployment, to_cpp
    proto = Protocol(compilation=[CompileEntry(
        directory=f'{TREE}', command='gfortran -c src/a.f',
        file=f'{TREE}/src/a.f', output=f'{TREE}/a.o', stem='src/a',
        language='fortran')])
    dep = Deployment(tree=tmp_path / 't', cpp_root=f'{TREE}/cpp',
                     runtime_include=str(tmp_path),
                     object_rule='source_name')
    out = to_cpp(proto, 'gfortran->g++', dep).protocol.compilation[0].output
    assert out.endswith('a.cpp.o'), out


def test_a_deployment_without_the_deployment_facts_is_refused(tmp_path):
    """The protocol cannot carry these, so a caller must state them."""
    from scripts_v2.protocol_variant import Deployment
    with pytest.raises(Exception):
        Deployment(tree=tmp_path, cpp_root='', runtime_include=str(tmp_path))
    with pytest.raises(Exception):
        Deployment(tree=tmp_path, cpp_root=f'{TREE}/cpp', runtime_include='')
    with pytest.raises(Exception):
        Deployment(tree=tmp_path, cpp_root='relative/cpp',
                   runtime_include=str(tmp_path))


def test_the_mapping_is_deterministic(fortran_protocol, deployment):
    """Same inputs, same bytes — a flip loop regenerates this constantly."""
    from scripts_v2.protocol_variant import to_cpp
    a = to_cpp(fortran_protocol, 'gfortran->g++', deployment)
    b = to_cpp(fortran_protocol, 'gfortran->g++', deployment)
    assert a.protocol.to_json() == b.protocol.to_json()


# ── the point: a state table can now be honoured ──────────────

def test_an_all_pass_state_now_reaches_every_stem(fortran_protocol, mapping):
    """Without the C++ side a state table is inert; with it, it decides.

    Measured on the real corpus: every stem came back `missing` and built as
    Fortran because there was no C++ entry to choose.  That is the failure
    this whole mapping exists to remove, so it is asserted directly.
    """
    from scripts_v2.edd.flip import select

    fortran = select(fortran_protocol, {}, default='fortran')
    assert not fortran.missing

    # The flow's view: the C++ protocol IS the protocol when a state asks
    # for conversion.  Selecting the C++ side alone with no state must be
    # uniformly C++ and silent.
    cpp_selection = select(mapping.protocol, {}, default='cpp')
    assert not cpp_selection.missing, cpp_selection.missing
    assert {e.language for e in cpp_selection.entries} == {'cpp'}

    # And the FORTRAN protocol, told to convert, can now be satisfied by
    # pairing it with the derived one instead of reporting every stem.
    state = {f'src/{s}.f': 'PASS'
             for s in ('main', 'alpha', 'beta', 'gamma', 'delta')}
    from scripts_v2.edd.flip import _state_for_stems, variants_of
    from scripts_v2.protocol_variant import merge_variants
    merged = merge_variants(fortran_protocol, mapping.protocol)
    chosen = select(merged, state, default='fortran')
    assert not chosen.missing, chosen.missing
    assert {e.language for e in chosen.entries} == {'cpp'}
    # Sanity: the helper the pairing rests on is not silently empty.
    assert _state_for_stems(state, variants_of(merged))


def test_merging_two_protocols_is_the_identity_on_either_alone(
        fortran_protocol, mapping):
    """Pairing is how a flip sees both forms; it must not invent entries."""
    from scripts_v2.edd.flip import variants_of
    from scripts_v2.protocol_variant import merge_variants
    both = merge_variants(fortran_protocol, mapping.protocol)
    assert len(both.compilation) == (len(fortran_protocol.compilation)
                                     + len(mapping.protocol.compilation))
    for stem, forms in variants_of(both).items():
        assert set(forms) == {'fortran', 'cpp'}, stem


# ── a corpus that ships C is not a state mismatch ─────────────

def test_a_stem_with_one_form_keeps_it_when_the_state_is_silent(
        fortran_protocol, mapping, tmp_path):
    """A corpus's own C units have no Fortran form and need no conversion.

    Measured on MYSTRAN: 243 of its 3349 units are C the corpus ships.  They
    are not flip candidates — there is nothing to flip — so a state table,
    which names the Fortran stems to convert, says nothing about them.  Read
    as "the state wants fortran and the protocol has only cpp" they became
    243 diagnostics, and a diagnostic that fires on a healthy corpus is one
    nobody will read when it matters.
    """
    from scripts_v2.edd.flip import select
    from alcorpora.private_protocol import CompileEntry
    from scripts_v2.protocol_variant import merge_variants

    native = CompileEntry(
        directory=f'{TREE}', command='cc -c src/native.c -o src/native.o',
        file=f'{TREE}/src/native.c', output=f'{TREE}/src/native.o',
        stem='src/native', language='cpp')
    proto = Protocol(compilation=[*fortran_protocol.compilation, native],
                     products=fortran_protocol.products)
    merged = merge_variants(proto, mapping.protocol)

    # The state names only the Fortran stems — exactly what the flow's own
    # state table contains.
    state = {f'src/{s}.f': 'PASS'
             for s in ('main', 'alpha', 'beta', 'gamma', 'delta')}
    sel = select(merged, state, default='fortran')
    assert not sel.missing, sel.missing
    native = [e for e in sel.entries if e.stem == 'src/native']
    assert len(native) == 1 and native[0].language == 'cpp'


def test_a_state_that_asks_for_a_form_that_does_not_exist_is_still_reported(
        fortran_protocol):
    """Silence for the un-named must not silence the genuinely impossible.

    The check this replaces was load-bearing: it is what caught a protocol
    with one form per stem being driven by an all-PASS state table.  So it
    has to stay loud for a stem the state NAMES and that has only the other
    form — which is precisely the shape that made 6794 diagnostics.
    """
    from scripts_v2.edd.flip import select
    state = {f'src/{s}.f': 'PASS'
             for s in ('main', 'alpha', 'beta', 'gamma', 'delta')}
    sel = select(fortran_protocol, state, default='fortran')
    assert len(sel.missing) == len(fortran_protocol.compilation)
    assert 'wants cpp' in sel.missing[0]


def test_the_flat_build_refuses_a_state_it_cannot_honour(
        fortran_protocol, tmp_path):
    """A build that silently does not match the state is the worst outcome.

    The refusal now lives where the two inputs still meet — the EDD flip's
    ``select`` reports every stem the state names and the protocol cannot
    honour.  It is the caller's to read; a caller that drops it produces a
    pure-Fortran build that LOOKS like the state was applied.  Measured: 6794
    diagnostics written and dropped.
    """
    from scripts_v2.edd.flip import reconcile_state, select
    state = {'src/main.f': 'PASS'}
    rec = reconcile_state(fortran_protocol, state, default='fortran')
    sel = select(fortran_protocol, rec.state, default='fortran')
    assert sel.missing, 'a state the protocol cannot honour was accepted'
    assert 'main' in ' '.join(sel.missing)


def test_the_flat_build_accepts_a_honourable_state(fortran_protocol, mapping,
                                                   tmp_path):
    """The same call succeeds once both forms are supplied."""
    from alcorpora.flat_cmake import flat_cmake
    from scripts_v2.edd.flip import reconcile_state, select
    from scripts_v2.protocol_variant import merge_variants
    merged = merge_variants(fortran_protocol, mapping.protocol)
    rec = reconcile_state(merged, {'src/main.f': 'PASS'}, default='fortran')
    single = select(merged, rec.state, default='fortran')
    assert not single.missing, single.missing
    out = flat_cmake(single.as_protocol(merged), tree=tmp_path / 't',
                     extra_includes=[str(tmp_path)])
    text = Path(out).read_text()
    # the state's choice reached the build: the executable's member is the
    # C++ form — compiled by the C++ driver, and the object the product
    # depends on is the `.cpp.o`, not the `.f.o`.
    exe = re.search(r'add_custom_command\(OUTPUT "[^"]*bin/main"(.*?)'
                    r'VERBATIM\)', text, re.S).group(1)
    assert 'main.cpp.o' in exe, exe
    assert 'main.f.o' not in exe, exe
