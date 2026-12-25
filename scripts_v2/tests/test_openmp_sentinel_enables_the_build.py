"""An OpenMP sentinel in a COMPILED source turns the whole corpus's build on.

The rule is the user's: once the source code it builds contains OpenMP
statements, the corpus must be built with the OpenMP flags — otherwise a
directive the source stated is silently inactive (``!$omp`` outside a
``-fopenmp`` build is a comment to the Fortran compiler and nothing at all
in the converted C++).  So the flag is DERIVED FROM A SOURCE FACT, not
chosen: no corpus config declares OpenMP, and a corpus with no sentinels
gets byte-identical flags.

Two things this file exists to pin, because both are silent when wrong:

**The scan is over COMPILED sources, not the corpus tree.**  A corpus
vendors sources it never compiles (MYSTRAN's ``submodules/``, toml-f's
fetched ``_deps`` copies, a ``build/`` mirror of a generated source).  A
tree-wide grep finds sentinels in those and turns OpenMP on for a corpus
whose build never sees one.  The scope is the units the protocol actually
compiles — ``compile_commands[].file`` — and the benchmark corpora are
measured against exactly that list.

**The flag has to reach all three surfaces.**  The Fortran/origin compile,
the converted C++ compile, and the LINK line: OpenMP's runtime lives in
``libgomp``, so a build that enables the pragmas but not the link fails at
``undefined reference to omp_get_thread_num_``.  The spelling is a property
of the driver, so it lives in the driver tables beside every other flag
decision (``-qopenmp`` for the Intel drivers, ``-fopenmp`` for the GNU
ones) — and a flag is only added to a command whose driver understands it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from alcorpora.private_protocol import TREE, CompileEntry, Product, Protocol

REPO = Path(__file__).resolve().parents[2]

_OMP_SOURCE = """program p
  integer :: i, acc
  acc = 0
  !$omp parallel do reduction(+:acc)
  do i = 1, 10
    acc = acc + i
  end do
  print *, acc
end program
"""

_PLAIN_SOURCE = """program p
  integer :: i, acc
  acc = 0
  do i = 1, 10
    acc = acc + i
  end do
  print *, acc
end program
"""


def _write(tmp_path: Path, *, compiled_has_omp: bool,
           uncompiled_has_omp: bool) -> dict:
    """A corpus whose protocol compiles ONE source, plus a tree-only source.

    Two of these land in one test's ``tmp_path`` (the "carries the answer"
    test compares the two), so the corpus root is keyed on the flags.
    """
    tmp_path = tmp_path / f'c{int(compiled_has_omp)}u{int(uncompiled_has_omp)}'
    tmp_path.mkdir(parents=True, exist_ok=True)
    tree = tmp_path / 'tree'
    src = tree / 'src'
    src.mkdir(parents=True)
    (src / 'compiled.f90').write_text(
        _OMP_SOURCE if compiled_has_omp else _PLAIN_SOURCE)
    # A source that sits in the corpus tree but is NOT in the compile list —
    # a vendored/generated file, exactly the false trigger the scope excludes.
    (src / 'untracked.f90').write_text(
        _OMP_SOURCE if uncompiled_has_omp else _PLAIN_SOURCE)

    proto = {
        'protocol_version': 1,
        'comment': 'fixture',
        'compile_commands': [
            {'directory': f'{TREE}/src',
             'command': f'gfortran -c {TREE}/src/compiled.f90 -o compiled.o',
             'file': f'{TREE}/src/compiled.f90', 'output': 'compiled.o',
             'stem': 'src/compiled', 'variant': 'fortran'},
        ],
        'products': [
            {'output': f'{TREE}/lib/libx.a', 'kind': 'archive',
             'members': ['src/compiled']},
            {'output': f'{TREE}/bin/app', 'kind': 'exe', 'driver': 'gfortran',
             'members': ['src/compiled'], 'libs': [f'{TREE}/lib/libx.a']},
        ],
        'generated_inputs': [],
    }
    proto_path = tmp_path / 'protocol.json'
    proto_path.write_text(json.dumps(proto))
    return {'protocol': {'fortran': str(proto_path)}, 'tree_root': str(tree),
            'target_dir': str(tmp_path / 'build'),
            'corpus_root': str(tmp_path), '_config_dir': str(tmp_path)}


@pytest.fixture()
def no_omp(tmp_path):
    return _write(tmp_path, compiled_has_omp=False, uncompiled_has_omp=False)


@pytest.fixture()
def compiled_omp(tmp_path):
    return _write(tmp_path, compiled_has_omp=True, uncompiled_has_omp=False)


# ── detection ─────────────────────────────────────────────────────

def test_a_compiled_sentinel_is_detected(compiled_omp):
    from scripts_v2.edd.builder_seam import openmp_sources
    assert openmp_sources(compiled_omp) == [f'{TREE}/src/compiled.f90']


def test_no_sentinel_anywhere_is_not_detected(no_omp):
    from scripts_v2.edd.builder_seam import openmp_sources
    assert openmp_sources(no_omp) == []


def test_a_sentinel_in_an_UNCOMPILED_source_does_not_trigger(tmp_path):
    """The scope is the compiled list, never the corpus tree.

    The real case this excludes: MYSTRAN ships
    ``submodules/superlu/FORTRAN/test_omp.F``, a file with OpenMP directives
    that appears in no compile entry.  A tree-wide search would turn OpenMP
    on for the whole corpus because of it.
    """
    from scripts_v2.edd.builder_seam import openmp_sources
    cfg = _write(tmp_path, compiled_has_omp=False, uncompiled_has_omp=True)
    assert openmp_sources(cfg) == []


def test_the_layout_carries_the_answer(compiled_omp, no_omp):
    from scripts_v2.edd.builder_seam import layout_from_config
    a = layout_from_config(compiled_omp,
                           target_dir=Path(compiled_omp['target_dir']))
    b = layout_from_config(no_omp, target_dir=Path(no_omp['target_dir']))
    assert a.openmp is True
    assert b.openmp is False


# ── the spelling is a driver-table fact ───────────────────────────

def test_every_driver_declares_its_openmp_flag():
    from scripts_v2.protocol_variant import driver_family
    assert driver_family('gfortran')['openmp_flag'] == '-fopenmp'
    assert driver_family('g++')['openmp_flag'] == '-fopenmp'
    assert driver_family('clang++')['openmp_flag'] == '-fopenmp'
    assert driver_family('ifort')['openmp_flag'] == '-qopenmp'
    assert driver_family('icpc')['openmp_flag'] == '-qopenmp'


def test_the_pair_reports_both_sides_spellings():
    from scripts_v2.protocol_variant import openmp_flags_for
    assert openmp_flags_for('gfortran->g++') == ('-fopenmp', '-fopenmp')


# ── the converted C++ compile ─────────────────────────────────────

def _deployment(**kw):
    from scripts_v2.protocol_variant import Deployment
    base = dict(tree=Path('/tmp/t'), cpp_root=f'{TREE}/cpp',
                runtime_include='/r', openmp=False)
    base.update(kw)
    return Deployment(**base)


def test_the_cxx_compile_gets_the_flag_only_when_openmp_is_on():
    from scripts_v2.protocol_variant import _pair, cpp_flags_for
    table = _pair('gfortran->g++')
    off = cpp_flags_for('gfortran -c -O2 x.f90', _deployment(), table)
    on = cpp_flags_for('gfortran -c -O2 x.f90', _deployment(openmp=True),
                       table)
    assert '-fopenmp' not in off
    assert on.count('-fopenmp') == 1


# ── the Fortran/origin compile and the link line ──────────────────

def _protocol():
    return Protocol(
        compilation=[
            CompileEntry(
                directory=TREE, command=f'gfortran -O2 -c {TREE}/a.f90 -o a.o',
                file=f'{TREE}/a.f90', output='a.o', stem='a',
                language='fortran'),
            CompileEntry(
                directory=TREE,
                command=f'g++ -O2 -fopenmp -c {TREE}/cpp/a.cpp -o a.cpp.o',
                file=f'{TREE}/cpp/a.cpp', output='a.cpp.o', stem='a',
                language='cpp'),
        ],
        products=[
            Product(output=f'{TREE}/lib/libx.a', kind='archive',
                    command=f'ar crs {TREE}/lib/libx.a a.o'),
            Product(output=f'{TREE}/bin/app', kind='exe', driver='gfortran',
                    command=f'gfortran -o {TREE}/bin/app a.o',
                    stems=('a',)),
        ])


def _entry(proto, stem):
    return [e for e in proto.compilation if e.stem == stem][0]


def _apply(tmp_path, proto, *, openmp):
    from scripts_v2.edd.generic_builder import CorpusLayout, GenericBuilder
    lay = CorpusLayout(target_dir=tmp_path, config_dir=tmp_path,
                       protocol_fortran='protocol.json',
                       runtime_include=str(REPO / 'src' / 'alforce'),
                       driver_pair='gfortran->g++', openmp=openmp)
    return GenericBuilder(lay)._with_openmp(proto)


def test_the_fortran_compile_gets_the_source_flag(tmp_path):
    out = _apply(tmp_path, _protocol(), openmp=True)
    assert '-fopenmp' in _entry(out, 'a').command_line()


def test_the_link_line_gets_the_flag(tmp_path):
    out = _apply(tmp_path, _protocol(), openmp=True)
    exe = [p for p in out.products if p.kind == 'exe'][0]
    assert '-fopenmp' in exe.command


def test_a_converted_member_links_with_the_target_drivers_switch(tmp_path):
    """A C++-driven link must resolve libgomp against the C++ driver."""
    out = _apply(tmp_path, _protocol(), openmp=True)
    exe = [p for p in out.products if p.kind == 'exe'][0]
    assert exe.command.split()[0] == 'gfortran'
    assert exe.command.split()[1] == '-fopenmp'


def test_an_archive_command_is_left_alone(tmp_path):
    """`ar` is not a compiler: `-fopenmp` there is an argument it cannot take."""
    out = _apply(tmp_path, _protocol(), openmp=True)
    arc = [p for p in out.products if p.kind == 'archive'][0]
    assert '-fopenmp' not in arc.command


def test_nothing_changes_when_the_corpus_has_no_sentinel(tmp_path):
    before = _protocol()
    out = _apply(tmp_path, before, openmp=False)
    assert [e.command_line() for e in out.compilation] == \
           [e.command_line() for e in before.compilation]
    assert [p.command for p in out.products] == \
           [p.command for p in before.products]


def test_a_flag_already_present_is_not_duplicated(tmp_path):
    proto = Protocol(compilation=[CompileEntry(
        directory=TREE,
        command=f'gfortran -O2 -fopenmp -c {TREE}/a.f90 -o a.o',
        file=f'{TREE}/a.f90', output='a.o', stem='a', language='fortran')])
    out = _apply(tmp_path, proto, openmp=True)
    assert _entry(out, 'a').command_line().count('-fopenmp') == 1


def test_a_cmake_shaped_link_line_keeps_its_shell_form(tmp_path):
    """A recorded link line is a SHELL line: `: && gfortran ... @objs`.

    The driver is not argv[0], and the line must not be re-joined from a
    token list — `shlex.join` would turn `&&` into a quoted argument and the
    line would run nothing.
    """
    proto = Protocol(
        compilation=[CompileEntry(
            directory=TREE, command=f'gfortran -O2 -c {TREE}/a.f90 -o a.o',
            file=f'{TREE}/a.f90', output='a.o', stem='a',
            language='fortran')],
        products=[Product(output=f'{TREE}/bin/app', kind='exe',
                          driver='gfortran',
                          command=(f': && /usr/bin/x86_64-linux-gnu-gfortran-15'
                                   f' -Wl,--dependency-file=l.d -O2 @{{objs}}'
                                   f' -o {TREE}/bin/app'),
                          stems=('a',))])
    out = _apply(tmp_path, proto, openmp=True)
    cmd = out.products[0].command
    assert cmd.startswith(': && ')
    assert ' -fopenmp ' in cmd
    assert cmd.index('-fopenmp') > cmd.index('&&')
    assert "'&&'" not in cmd and '"&&"' not in cmd


def test_the_derived_cpp_protocol_carries_the_flag(tmp_path):
    """The flip's own path: `to_cpp` must get the OpenMP flag too."""
    from scripts_v2.edd.generic_builder import CorpusLayout, GenericBuilder
    lay = CorpusLayout(target_dir=tmp_path, config_dir=tmp_path,
                       protocol_fortran='protocol.json',
                       runtime_include=str(REPO / 'src' / 'alforce'),
                       driver_pair='gfortran->g++', openmp=True)
    b = GenericBuilder(lay)
    out = b._with_openmp(b._derive_cpp(tmp_path, _protocol()))
    assert '-fopenmp' in _entry(out, 'a').command_line()


# ── a sentinel the source itself makes CONDITIONAL ────────────────

_GUARDED_OMP_SOURCE = """program p
  integer :: i, acc, nth
  acc = 0
  nth = 1
#if defined(_OPENMP)
  !$omp parallel
  nth = omp_get_num_threads()
  !$omp end parallel
#endif
  !$omp parallel do reduction(+:acc)
  do i = 1, 10
    acc = acc + i
  end do
  print *, acc
end program
"""


def _write_source(tmp_path: Path, name: str, text: str) -> dict:
    """A one-source corpus whose compiled file holds exactly *text*."""
    root = tmp_path / name
    tree = root / 'tree'
    src = tree / 'src'
    src.mkdir(parents=True)
    (src / 'c.f90').write_text(text)
    proto = {
        'protocol_version': 1,
        'comment': 'fixture',
        'compile_commands': [
            {'directory': f'{TREE}/src',
             'command': f'gfortran -O2 -c {TREE}/src/c.f90 -o c.o',
             'file': f'{TREE}/src/c.f90', 'output': 'c.o',
             'stem': 'src/c', 'variant': 'fortran'},
        ],
        'products': [
            {'output': f'{TREE}/bin/app', 'kind': 'exe', 'driver': 'gfortran',
             'members': ['src/c']},
        ],
        'generated_inputs': [],
    }
    p = root / 'protocol.json'
    p.write_text(json.dumps(proto))
    return {'protocol': {'fortran': str(p)}, 'tree_root': str(tree),
            'target_dir': str(root / 'build'), 'corpus_root': str(root),
            '_config_dir': str(root)}


def test_a_sentinel_inside_an_OPENMP_GUARD_is_not_unconditional(tmp_path):
    """A directive the SOURCE makes conditional is not a requirement.

    The user's rule is about a directive the source STATES: without the
    flags it silently becomes a comment, so the corpus must be built with
    them.  That reasoning does not extend to a directive the source puts
    behind ``#if defined(_OPENMP)`` — there the source itself says "only
    when OpenMP is on", and the corpus's own build answers that question
    with its compile commands.

    Measured on the LAPACK corpus, which is why this matters: all ten of
    its sentinel-bearing sources guard them this way, and NONE of its 6794
    recorded compile commands carries an OpenMP switch.  Enabling the flag
    therefore ran the converted product in a parallel mode the reference
    never had — ``iparam2stage`` read ``omp_get_num_threads()`` as 24 where
    the reference read 1, and the resulting ``ssg`` run deadlocked in
    libgomp's barrier (11.7 s for 2000 trivial parallel regions against
    0.05 s with the spin-wait off) until ctest's 60 s budget expired.

    So the predicate asks the preprocessor: a sentinel still counts when NO
    enclosing conditional tests ``_OPENMP``.
    """
    from scripts_v2.edd.builder_seam import openmp_sources
    cfg = _write_source(tmp_path, 'guarded', _GUARDED_OMP_SOURCE)
    # The second, UNGUARDED ``!$omp parallel do`` in the same file is a
    # stated requirement, so this fixture alone is not enough to prove the
    # exclusion — it pins that the guard does not swallow its siblings.
    assert openmp_sources(cfg) == [f'{TREE}/src/c.f90']


def test_a_file_whose_every_sentinel_is_guarded_does_not_trigger(tmp_path):
    """The LAPACK/MYSTRAN shape: every directive behind the guard."""
    from scripts_v2.edd.builder_seam import openmp_sources
    only_guarded = """program p
  integer :: nth
  nth = 1
#if defined(_OPENMP)
  !$omp parallel
  nth = omp_get_num_threads()
  !$omp end parallel
#endif
  print *, nth
end program
"""
    cfg = _write_source(tmp_path, 'allguarded', only_guarded)
    assert openmp_sources(cfg) == []


def _write_multi_sources(
    tmp_path: Path,
    name: str,
    files: dict[str, str],
    *,
    extra_fflags: str = '',
) -> dict:
    root = tmp_path / name
    tree = root / 'tree'
    src = tree / 'src'
    src.mkdir(parents=True)
    entries = []
    stems = []
    for fname, content in files.items():
        (src / fname).write_text(content)
        stem = f'src/{Path(fname).stem}'
        stems.append(stem)
        flags = f'{extra_fflags} ' if extra_fflags else ''
        entries.append({
            'directory': f'{TREE}/src',
            'command': f'gfortran {flags}-c {TREE}/src/{fname} -o {Path(fname).stem}.o',
            'file': f'{TREE}/src/{fname}',
            'output': f'{Path(fname).stem}.o',
            'stem': stem,
            'variant': 'fortran',
        })
    proto = {
        'protocol_version': 1,
        'comment': name,
        'compile_commands': entries,
        'products': [
            {'output': f'{TREE}/bin/app', 'kind': 'exe', 'driver': 'gfortran',
             'members': stems},
        ],
        'generated_inputs': [],
    }
    proto_path = root / 'protocol.json'
    proto_path.write_text(json.dumps(proto))
    return {'protocol': {'fortran': str(proto_path)}, 'tree_root': str(tree),
            'target_dir': str(root / 'build'), 'corpus_root': str(root),
            '_config_dir': str(root)}


def test_conditional_openmp_use_of_missing_module_suppresses_synthesized_openmp(tmp_path):
    from scripts_v2.edd.builder_seam import layout_from_config, openmp_sources
    cfg = _write_multi_sources(
        tmp_path,
        'missing_cond_mod',
        {
            'a.f90': 'subroutine a()\n!$omp critical\n!$omp end critical\nend subroutine\n',
            'b.f90': 'program b\n!$ use MissingOmpMod, only: s\nend program\n',
        },
    )
    assert openmp_sources(cfg) == []
    assert layout_from_config(cfg, target_dir=Path(cfg['target_dir'])).openmp is False


def test_conditional_openmp_use_of_standard_or_provided_module_keeps_openmp(tmp_path):
    from scripts_v2.edd.builder_seam import layout_from_config, openmp_sources
    cfg = _write_multi_sources(
        tmp_path,
        'provided_cond_mod',
        {
            'a.f90': 'subroutine a()\n!$omp critical\n!$omp end critical\nend subroutine\n',
            'p.f90': 'module ProvidedOmpMod\nend module ProvidedOmpMod\n',
            'b.f90': 'program b\n!$ use omp_lib\n!$ use ProvidedOmpMod\nend program\n',
        },
    )
    assert openmp_sources(cfg) == [f'{TREE}/src/a.f90']
    assert layout_from_config(cfg, target_dir=Path(cfg['target_dir'])).openmp is True


def test_protocol_with_explicit_openmp_flag_not_suppressed(tmp_path):
    from scripts_v2.edd.builder_seam import openmp_sources
    cfg = _write_multi_sources(
        tmp_path,
        'explicit_omp_flag',
        {
            'a.f90': 'subroutine a()\n!$omp critical\n!$omp end critical\nend subroutine\n',
            'b.f90': 'program b\n!$ use MissingOmpMod, only: s\nend program\n',
        },
        extra_fflags='-fopenmp',
    )
    assert openmp_sources(cfg) == [f'{TREE}/src/a.f90']
