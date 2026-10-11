"""One flat CMake build for ONE state, generated from the protocol.

The flow flips individual units between their Fortran and C++ forms and
rebuilds.  Doing that by hand means editing build files per corpus and per
flip, which is where the per-corpus builder modules came from — three
implementations of the same idea, each with its own conventions.  This is
that idea expressed once: a protocol says what the build is, a state table
says which form each unit takes, and the two produce a CMakeLists.txt.

The load-bearing property is that **the link line follows the state**.  A
product's members are recorded as STEMS, so flipping `isamax` from Fortran
to C++ changes which object the link line names without the product
changing.  A member recorded as `isamax.f.o` would pin the link line to one
form: the converted unit drops out of the archive and the build dies on an
undefined reference to a symbol with no file to point at.

The other properties that make this usable for a flip loop:

* the two forms do NOT share an object name, so switching back and forth
  does not recompile what did not change;
* a Fortran unit that still `use`s a module must still find its provider,
  which is what the `provides`/`uses` graph is for;
* the same state must produce the same file, byte for byte.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from alcorpora.private_protocol import TREE, CompileEntry, Product, Protocol


def _unit(stem: str, src: Path, command: str, **kw) -> CompileEntry:
    kw.setdefault('language', 'fortran')
    form = 'cpp' if kw['language'] == 'cpp' else 'f'
    return CompileEntry(directory=str(src.parent), command=command,
                        file=str(src), output=f'{TREE}/{stem}.{form}.o',
                        stem=stem, **kw)


def _single(proto: Protocol, state: dict[str, str]):
    """(protocol, state) -> the single-form protocol ALC's ``flat_cmake`` eats.

    The flip lives in EDD now: ``reconcile_state`` applies the layering (a
    provider whose Fortran consumers remain goes back to TODO) and ``select``
    picks each stem's form.  ALC's ``flat_cmake`` takes the result directly.
    """
    from scripts_v2.edd.flip import reconcile_state, select
    rec = reconcile_state(proto, state, default='fortran')
    return select(proto, rec.state, default='fortran').as_protocol(proto)


def _flat(proto: Protocol, state: dict[str, str], tree, *, extra=()):
    from alcorpora.flat_cmake import flat_cmake
    return Path(flat_cmake(_single(proto, state), tree=tree,
                           extra_includes=[str(e) for e in extra]))


@pytest.fixture()
def corpus(tmp_path: Path):
    """Three units, one archive, one executable — a small but real shape.

    Every switchable unit carries BOTH forms, because that is what makes a
    flip possible: `isamax.f` and `isamax.cpp` are two entries with one stem.
    A unit with only its Fortran entry cannot be converted at all, and a
    fixture that gives it one would test a state the flow can never reach.
    """
    src = tmp_path / 'source'
    src.mkdir()
    for n in ('main.f', 'main.cpp', 'alpha.f', 'alpha.cpp', 'beta.f',
              'beta.cpp'):
        (src / n).write_text('      subroutine s\n      end\n')
    comp = [
        _unit('source/main', src / 'main.f', 'gfortran -c main.f'),
        _unit('source/main', src / 'main.cpp', 'c++ -c main.cpp',
              language='cpp'),
        _unit('source/alpha', src / 'alpha.f', 'gfortran -c alpha.f',
              provides=('m_alpha',)),
        _unit('source/alpha', src / 'alpha.cpp', 'c++ -c alpha.cpp',
              language='cpp'),
        _unit('source/beta', src / 'beta.f', 'gfortran -c beta.f',
              uses=('m_alpha',)),
        _unit('source/beta', src / 'beta.cpp', 'c++ -c beta.cpp',
              language='cpp'),
    ]
    p = Protocol(
        compilation=comp,
        products=[
            Product(output=f'{TREE}/lib/libx.a', kind='archive',
                    stems=('source/alpha', 'source/beta')),
            Product(output=f'{TREE}/bin/x', kind='exe',
                    stems=('source/main',), libs=(f'{TREE}/lib/libx.a',),
                    driver='c++'),
        ],
        comment='a corpus')
    return src, p


def _write(path: Path, text: str):
    path.write_text(text)
    return path


# ── the generated file ────────────────────────────────────────

def test_a_state_produces_one_cmakelists(tmp_path, corpus):
    src, proto = corpus
    # `beta` USES `m_alpha`, so converting the PROVIDER first is a state
    # the loop cannot reach; converting the CONSUMER is the direction it
    # goes.  Same property under test -- a member building from its `.cpp`.
    out = _flat(proto, {'source/beta': 'PASS', 'source/alpha': 'TODO',
                        'source/main': 'TODO'}, tmp_path)
    assert 'CMakeLists.txt' in Path(out).name or Path(out).exists()


def test_it_says_it_is_generated_and_must_not_be_committed(tmp_path, corpus):
    src, proto = corpus
    text = _flat(proto, {}, tmp_path).read_text()
    low = text.lower()
    assert 'generated' in low and 'do not edit' in low


def test_the_same_state_gives_the_same_bytes(tmp_path, corpus):
    """Determinism: a regenerated build must not churn for no reason."""
    src, proto = corpus
    state = {'source/beta': 'PASS'}
    a = _flat(proto, dict(state), tmp_path / 'a').read_text()
    b = _flat(proto, dict(state), tmp_path / 'b').read_text()
    a = a.replace(str(tmp_path / 'a'), '<TREE>')
    b = b.replace(str(tmp_path / 'b'), '<TREE>')
    assert a == b


# ── the flip ──────────────────────────────────────────────────

def test_a_converted_unit_is_built_from_its_cpp(tmp_path, corpus):
    src, proto = corpus
    text = _flat(proto, {'source/beta': 'PASS'}, tmp_path).read_text()
    assert 'beta.cpp' in text, 'a PASS unit was not built from its C++ form'
    assert 'alpha.f' in text, 'a TODO unit was not left in Fortran'


def test_the_link_line_follows_the_flip_without_being_edited(tmp_path, corpus):
    """The property that makes a flip possible at all.

    A product names its members as STEMS, so the same product definition
    serves both states — only which object each member resolves to follows
    the flip.  A member spelled `beta.f.o` would pin the link line to one
    form: converting the unit removes that object from the archive while the
    link line still asks for it.
    """
    src, proto = corpus

    def _archive_deps(tree, state):
        text = _flat(proto, state, tree).read_text()
        block = re.search(r'add_custom_command\(OUTPUT "[^"]*libx\.a"(.*?)'
                          r'VERBATIM\)', text, re.S).group(1)
        return {p.replace(str(tree), '<TREE>')
                for p in re.findall(r'DEPENDS "([^"]+)"', block)}

    before = _flat(proto, {}, tmp_path / 'b1').read_text()
    after = _flat(proto, {'source/beta': 'PASS'}, tmp_path / 'b2').read_text()
    # the archive definition is the SAME stems in both states; that is what
    # "the link line follows the state" means -- the definition does not
    # change, only which object each member resolves to.
    b1 = _archive_deps(tmp_path / 'b1', {})
    b2 = _archive_deps(tmp_path / 'b2', {'source/beta': 'PASS'})
    assert len(b1) == 2 and len(b2) == 2, (b1, b2)
    assert b1 - b2 == {'<TREE>/source/beta.f.o'}, (b1, b2)
    assert b2 - b1 == {'<TREE>/source/beta.cpp.o'}, (b1, b2)
    assert '<TREE>/source/alpha.f.o' in b1 & b2
    # and which SOURCE each member compiles did change
    assert 'alpha.f' in before and 'beta.f' in before
    assert 'beta.cpp' in after


def test_both_forms_do_not_collide_on_one_object_name(tmp_path, corpus):
    """Consecutive flips must not recompile what did not change."""
    from scripts_v2.edd.flip import object_name_for
    assert object_name_for('source/alpha', 'fortran') != \
        object_name_for('source/alpha', 'cpp')


# ── the module graph ──────────────────────────────────────────

def test_a_fortran_unit_that_uses_a_module_keeps_a_fortran_provider(tmp_path,
                                                                   corpus):
    """Closure: a converted unit emits no .mod, so the provider must stay.

    Scheduling a consumer before its producer is the one state that cannot
    build at all — the Fortran unit would `use` a module nothing emits.
    """
    from scripts_v2.edd.flip import closure_violations
    src, proto = corpus
    bad = closure_violations(proto, {'source/alpha': 'PASS',
                                     'source/beta': 'TODO'})
    assert bad, 'a converted provider for a Fortran consumer was accepted'
    ok = closure_violations(proto, {'source/alpha': 'TODO',
                                    'source/beta': 'TODO'})
    assert ok == []


# ── what the state table may say ──────────────────────────────

def test_only_pass_and_wip_mean_converted(tmp_path, corpus):
    from scripts_v2.edd.flip import CONVERTED_STATES
    assert set(CONVERTED_STATES) == {'PASS', 'WIP'}


def test_a_stem_the_state_does_not_mention_keeps_its_fortran_form(tmp_path,
                                                                  corpus):
    src, proto = corpus
    text = _flat(proto, {}, tmp_path).read_text()
    assert 'alpha.f' in text and 'alpha.cpp' not in text


def test_the_tree_placeholder_is_expanded_before_it_reaches_cmake(tmp_path,
                                                                  corpus):
    """A `${TREE}` left in the text is read by CMake as an EMPTY variable.

    CMake spells its own variables `${...}`, so a leftover placeholder does
    not fail loudly — every path silently loses its root.
    """
    src, proto = corpus
    text = _flat(proto, {}, tmp_path).read_text()
    assert TREE not in text
    assert str(tmp_path) in text


def test_a_flag_with_no_operand_is_not_thereby_meaningless():
    """Arity and meaning are different questions, and collapsing them loses
    the flags that decide what the code DOES.

    `-fno-automatic`, `-fno-range-check`, `-O3` are single tokens.  A
    recovery that drops everything without an operand removes them silently,
    and the build still compiles -- with different semantics.  Measured on
    MYSTRAN: every one of its 3,349 units came back without `-fno-automatic`,
    which decides whether an uninitialised local is static.
    """
    from alcorpora.flat_cmake import flags_from_command
    cmd = ('gfortran -I/tmp/i -Wall -fno-automatic -fno-range-check -O3 '
           '-fallow-argument-mismatch -J/tmp/mod -fpreprocessed -c '
           '/tmp/x/a.f90 -o a.o')
    got = flags_from_command(cmd, '/tmp/x/a.f90')
    for keep in ('-fno-automatic', '-fno-range-check', '-O3',
                 '-fallow-argument-mismatch', '-Wall', '-I/tmp/i'):
        assert keep in got, f'{keep} was dropped: {got}'
    for gone in ('-fpreprocessed', '-J/tmp/mod', '-o', 'a.o', '-c'):
        assert gone not in got, f'{gone} was kept: {got}'


# ── the layering: a module's provider is not converted before its users ──

def test_a_state_that_strands_a_module_is_demoted_with_a_warning(tmp_path):
    """The layering is applied, not merely available.

    A converted unit emits no Fortran `.mod`.  So if `alpha` provides
    `alpha_mod` and `main` still compiles as Fortran and uses it, converting
    `alpha` alone leaves `main` with nothing to read — the build dies in
    `main`, naming a `.mod` in a file three steps from the cause.

    `closure_violations` has described this rule since the flat generator was
    written and was NEVER CALLED, so a violating state produced a build that
    looked fine until the compile step.  The state table is built by a loop
    that flips units one at a time; the rule belongs where the two inputs
    meet.
    """
    src = tmp_path / 's'
    src.mkdir()
    for n in ('alpha.f', 'alpha.cpp', 'main.f'):
        (src / n).write_text('      subroutine s\n      end\n')
    # Both forms of `alpha` exist, so the state CAN be honoured in the
    # selection sense -- what cannot be honoured is the LAYERING: `main`
    # stays Fortran and reads a `.mod` that the converted `alpha` no longer
    # writes.  That is the state the check has to catch.
    proto = Protocol(
        compilation=[
            _unit('source/alpha', src / 'alpha.f', 'gfortran -c alpha.f',
                  provides=('alpha_mod',)),
            _unit('source/alpha', src / 'alpha.cpp', 'c++ -c alpha.cpp',
                  language='cpp'),
            _unit('source/main', src / 'main.f', 'gfortran -c main.f',
                  uses=('alpha_mod',)),
        ],
        products=[Product(output=f'{TREE}/bin/app', kind='exe',
                          driver='gfortran',
                          stems=('source/alpha', 'source/main'))])
    # DEMOTED, not refused: `alpha` goes back to Fortran and the caller is
    # told.  The state table is an input, and an entry the module graph
    # cannot honour is one to bring back to TODO -- refusing would make the
    # loop re-derive a rule this function already knows.
    text = _flat(proto, {'source/alpha': 'PASS'}, tmp_path / 't').read_text()
    assert 'alpha.f' in text, 'the stranded provider was not put back'
    assert 'alpha.cpp' not in text


def test_the_state_the_loop_can_actually_reach_is_accepted(tmp_path):
    """Converting BOTH is the reachable state, and it must build.

    The flip loop converts a unit only when its Fortran consumers have
    already gone; the state that results is the closed one, and refusing it
    would make the loop unable to proceed at all.
    """
    src = tmp_path / 's'
    src.mkdir()
    for n in ('alpha.f', 'alpha.cpp', 'main.f', 'main.cpp'):
        (src / n).write_text('      subroutine s\n      end\n')
    proto = Protocol(
        compilation=[
            _unit('source/alpha', src / 'alpha.f', 'gfortran -c alpha.f',
                  provides=('alpha_mod',)),
            _unit('source/alpha', src / 'alpha.cpp', 'c++ -c alpha.cpp',
                  language='cpp'),
            _unit('source/main', src / 'main.f', 'gfortran -c main.f',
                  uses=('alpha_mod',)),
            _unit('source/main', src / 'main.cpp', 'c++ -c main.cpp',
                  language='cpp'),
        ],
        products=[Product(output=f'{TREE}/bin/app', kind='exe',
                          driver='gfortran',
                          stems=('source/alpha', 'source/main'))])
    state = {'source/alpha': 'PASS', 'source/main': 'PASS'}
    out = _flat(proto, state, tmp_path / 't')
    assert Path(out).is_file()


def test_a_converted_unit_using_a_module_nothing_provides_is_not_a_violation(
        tmp_path):
    """A cpp unit needs no `.mod`, so it can be converted whatever it used.

    The rule is one-directional: a REMAINING Fortran unit must still find
    its provider.  A converted unit that used to `use` something is fine —
    and `to_cpp` clears `uses` for exactly this reason.
    """
    src = tmp_path / 's'
    src.mkdir()
    for n in ('alpha.f', 'alpha.cpp'):
        (src / n).write_text('      subroutine s\n      end\n')
    proto = Protocol(
        compilation=[
            _unit('source/alpha', src / 'alpha.f', 'gfortran -c alpha.f',
                  provides=('alpha_mod',), uses=('other_mod',)),
            _unit('source/alpha', src / 'alpha.cpp', 'c++ -c alpha.cpp',
                  language='cpp'),
        ],
        products=[Product(output=f'{TREE}/bin/app', kind='exe',
                          driver='gfortran', stems=('source/alpha',))])
    out = _flat(proto, {'source/alpha': 'PASS'}, tmp_path / 't')
    assert Path(out).is_file()


# ── the reconciliation itself ─────────────────────────────────

def test_reconcile_state_reports_what_it_demoted(tmp_path):
    """A caller has to be able to PERSIST the demotion, so it is returned.

    `flat_cmake` warns; the loop has to write the reconciled table back to
    f2c_state.json, or the next run reads the same unreachable entry and
    demotes it again — a warning that fires every cycle is a warning nobody
    reads.
    """
    from scripts_v2.edd.flip import reconcile_state
    src = tmp_path / 's'
    src.mkdir()
    for n in ('alpha.f', 'alpha.cpp', 'main.f'):
        (src / n).write_text('      subroutine s\n      end\n')
    proto = Protocol(
        compilation=[
            _unit('source/alpha', src / 'alpha.f', 'gfortran -c alpha.f',
                  provides=('alpha_mod',)),
            _unit('source/alpha', src / 'alpha.cpp', 'c++ -c alpha.cpp',
                  language='cpp'),
            _unit('source/main', src / 'main.f', 'gfortran -c main.f',
                  uses=('alpha_mod',)),
        ],
        products=[Product(output=f'{TREE}/bin/app', kind='exe',
                          driver='gfortran', stems=('source/main',))])
    r = reconcile_state(proto, {'source/alpha': 'PASS'})
    assert r.demoted == ['source/alpha']
    assert r.state['source/alpha'] not in ('PASS', 'WIP')
    assert r.messages and 'alpha' in r.messages[0]


def test_reconcile_state_leaves_a_reachable_state_alone(tmp_path):
    """No violations, no demotions, no messages — silence means silence."""
    from scripts_v2.edd.flip import reconcile_state
    src = tmp_path / 's'
    src.mkdir()
    for n in ('alpha.f', 'main.f'):
        (src / n).write_text('      subroutine s\n      end\n')
    proto = Protocol(
        compilation=[
            _unit('source/alpha', src / 'alpha.f', 'gfortran -c alpha.f',
                  provides=('alpha_mod',)),
            _unit('source/main', src / 'main.f', 'gfortran -c main.f',
                  uses=('alpha_mod',)),
        ],
        products=[Product(output=f'{TREE}/bin/app', kind='exe',
                          driver='gfortran', stems=('source/main',))])
    r = reconcile_state(proto, {'source/main': 'PASS'})
    assert r.demoted == [] and r.messages == []
    assert r.state == {'source/main': 'PASS'}


def test_reconcile_state_reaches_a_fixed_point(tmp_path):
    """Demoting a provider can un-convert a unit another layer needed.

    One pass would leave the second layer stranded — the same defect one
    step later, and the harder one to see because the first pass looked like
    it worked.
    """
    from scripts_v2.edd.flip import reconcile_state
    src = tmp_path / 's'
    src.mkdir()
    for n in ('a.f', 'a.cpp', 'b.f', 'b.cpp', 'c.f'):
        (src / n).write_text('      subroutine s\n      end\n')
    # a -> provides ma ; b uses ma, provides mb ; c uses mb.
    proto = Protocol(
        compilation=[
            _unit('source/a', src / 'a.f', 'gfortran -c a.f',
                  provides=('ma',)),
            _unit('source/a', src / 'a.cpp', 'c++ -c a.cpp', language='cpp'),
            _unit('source/b', src / 'b.f', 'gfortran -c b.f',
                  provides=('mb',), uses=('ma',)),
            _unit('source/b', src / 'b.cpp', 'c++ -c b.cpp', language='cpp'),
            _unit('source/c', src / 'c.f', 'gfortran -c c.f', uses=('mb',)),
        ],
        products=[Product(output=f'{TREE}/bin/app', kind='exe',
                          driver='gfortran', stems=('source/c',))])
    r = reconcile_state(proto, {'source/a': 'PASS', 'source/b': 'PASS'})
    # Both have to come back: converting `b` strands `c`, and once `b` is
    # back, converting `a` strands `b`.
    assert set(r.demoted) == {'source/a', 'source/b'}, r.demoted


def test_the_preprocess_intermediate_is_not_kept_as_a_flag():
    """The compiled PREPROCESS INTERMEDIATE is the unit's source, not a flag.

    CMake compiles a scanned Fortran source in two steps: it preprocesses
    `la_xisnan.F90` into `la_xisnan-pp.f90` and compiles THAT.  The flags
    extractor drops the intermediate by comparing it to the unit's own source
    name — but CMake LOWERCASES the extension, so a `.F90` source's
    intermediate is `-pp.f90`.  A case-sensitive comparison missed it, the
    path stayed in the flag list, and it reached the compiler as a
    COMPILE_OPTION: a second input file.  Measured on a real corpus:
    `gfortran: fatal error: cannot specify '-o' with '-c' ... with multiple
    files`, and nothing replayed.
    """
    from alcorpora.flat_cmake import flags_from_command

    cmd = ('/usr/bin/gfortran -cpp -I/tree/src -J/tree/bin/mod -fPIC -O2 '
           '-DNDEBUG -frecursive '
           'CMakeFiles/_prod_1.dir/src/la_xisnan-pp.f90 '
           '-c -o CMakeFiles/_prod_1.dir/src/la_xisnan.o')
    flags = flags_from_command(cmd, '/src/la_xisnan.F90')

    assert not any('la_xisnan-pp' in f for f in flags), flags
    # The real flags survive; only the intermediate and the structural parts go.
    assert '-O2' in flags and '-DNDEBUG' in flags and '-frecursive' in flags
    assert '-c' not in flags and '-o' not in flags
