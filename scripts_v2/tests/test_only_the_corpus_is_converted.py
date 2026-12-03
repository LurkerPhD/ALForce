"""Only the corpus's OWN units are converted — not the libraries it links.

A corpus is vendored together with the third-party libraries its build links.
MYSTRAN ships ``submodules/{lapack,BLAS,superlu,metis,GKlib}`` beside its own
``Source/``, and its reference build compiles every one of them with
``enable_language(Fortran)`` into an ARCHIVE product
(``Binaries/lapack/lib/liblapack.a``, ...) that the corpus's own executable
then links.  That is the normal arrangement: LAPACK is built into a library
and MYSTRAN links it; MYSTRAN never compiles LAPACK's source as its own.

What that cost, measured on MYSTRAN: the conversion set had gone from the
corpus's 1964 own units to all 3106, and LAPACK's ``dp``
(``la_constants.f90``, ``kind(1.d0)``) collided by name with MYSTRAN's own
``dp`` (``LSQ_MYSTRAN.f90``, ``SELECTED_REAL_KIND(12,60)``) in a name-keyed
constant table — so ``real(wp)`` came out ``f2c_r4`` and TEST 4's ``dlartg``
returned ``r=0``.

The trap is that "not the corpus's" is NOT "sits outside the corpus's tree".
A corpus whose build GENERATES sources has units that are its own code living
in the build tree: LAPACK's 3489 ``*_64.f`` are made from its OWN
``BLAS/SRC``, ``SRC`` and ``TESTING`` sources by
``GenerateSuffixedSource.cmake``, and they are built into ``liblapack.a`` and
31 ``_64`` executables.  They are LAPACK's own second configuration and must
be converted — exactly as MYSTRAN's 570 generated ``_64`` units (made from
``submodules/lapack``, its VENDORED copy) must not.  Both are ``*_64.f`` in a
build directory; only the input each was made from tells them apart, and the
protocol records exactly that in a generated unit's ``depends``.

WHICH units are the corpus's is the PROTOCOL's answer (``own_roots``),
established by the onboarding skill from what the project itself declares it
vendored.  A consumer that re-derived it from a config field was computing an
answer the protocol already held, which is how one corpus came to be scoped two
ways — and the re-derivation is what dropped LAPACK's own 3489.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts_v2.build_plan import own_sources, resolve
from alcorpora.private_protocol import TREE, CompileEntry, Product, Protocol


def _tree(tmp_path: Path):
    """The two shapes the rule must tell apart, in ONE corpus.

    MYSTRAN's real shape: its own code lives under one directory and a
    vendored library under another, and the build generates a suffixed copy
    of units on BOTH sides.  The two generated sets are identical in
    suffix, in directory depth and in how they were made; only the input
    each was generated from separates them.
    """
    layout = {'checkout/Source': ('main.f', 'solver.f'),
              'checkout/submodules/lapack/SRC': ('dlartg.f', 'dlasq.f')}
    for rel, files in layout.items():
        d = tmp_path / rel
        d.mkdir(parents=True)
        for n in files:
            (d / n).write_text('      subroutine s\n      end\n')
    # The reference build copies both into its own tree; a protocol's stems
    # are measured from THERE, not from the checkout.
    tree = tmp_path / 'build'
    cap = tree / 'origin_release' / 'src_overlay'
    own, third = cap / 'Source', cap / 'submodules' / 'lapack' / 'SRC'
    # The generated copies land in the build tree, under whichever side made
    # them — so a path test cannot separate them and the input must.
    # LAPACK's shape for the corpus's own side (its `*_64.f` land under its
    # own `BLAS/SRC`), MYSTRAN's for the vendored side (its generated copies
    # land in the build tree, beside the library they belong to).
    gen_own, gen_third = (cap / 'Source' / 'own_64_sources',
                          cap / 'Binaries' / 'lapack' / 'vend_64_sources')
    for d, files in ((own, layout['checkout/Source']),
                     (third, layout['checkout/submodules/lapack/SRC'])):
        d.mkdir(parents=True, exist_ok=True)
        for n in files:
            (d / n).write_text('      subroutine s\n      end\n')
    gen_own.mkdir(parents=True)
    gen_third.mkdir(parents=True)
    return tree, own, third, gen_own, gen_third


def _protocol(path: Path, own, third, gen_own, gen_third) -> Path:
    """A protocol in the shape the extractor writes: stems from the TREE."""
    capture = own.parents[1]                      # .../src_overlay

    def entry(f: Path) -> CompileEntry:
        rel = f.relative_to(capture).with_suffix('')
        return CompileEntry(directory=str(f.parent),
                            command=f'gfortran -c {f} -o {f.stem}.o',
                            file=str(f), output=f'{TREE}/{rel}.o',
                            stem=str(rel), language='fortran')

    generated = []
    for src_dir, out_dir, tag in ((own, gen_own, 'own'),
                                  (third, gen_third, 'vend')):
        for f in sorted(src_dir.glob('*.[fF]*')):
            out = out_dir / f'{f.stem}_64.f'
            out.write_text('      subroutine s\n      end\n')
            generated.append({
                'output': str(out),
                'command': f'cmake -P GenerateSuffixedSource.cmake {f}',
                'depends': [str(f),
                            str(src_dir.parent / 'CMAKE'
                                / 'GenerateSuffixedSource.cmake')],
            })

    proto = Protocol(
        compilation=[entry(own / n) for n in ('main.f', 'solver.f')]
                    + [entry(third / n) for n in ('dlartg.f', 'dlasq.f')]
                    + [entry(p) for p in sorted(gen_own.glob('*.[fF]*'))]
                    + [entry(p) for p in sorted(gen_third.glob('*.[fF]*'))],
        products=[
            Product(output=f'{TREE}/Binaries/lapack/lib/liblapack.a',
                    kind='archive',
                    stems=('submodules/lapack/SRC/dlartg',
                           'submodules/lapack/SRC/dlasq')),
            Product(output=f'{TREE}/Binaries/mystran', kind='exe',
                    stems=('Source/main', 'Source/solver')),
        ],
        generated_inputs=generated,
        comment='a vendored corpus',
    )
    p = path / 'protocol_fortran.json'
    proto.save(p)
    return p


def _cfg(tmp_path: Path, tree: Path, proto: Path, **over) -> dict:
    cfg = {
        'tree_root': str(tree),
        'origin_instance': 'origin_release',
        'protocol': str(proto),
        '_config_dir': tmp_path,
    }
    cfg.update(over)
    return cfg


def _all_units(proto: Path) -> list[Path]:
    """Every unit the protocol compiles, as absolute file paths."""
    p = json.loads(Path(proto).read_text())
    return [Path(e['file']) for e in p['compile_commands']]


def _run(proto: Path) -> set[str]:
    """The basenames the scope keeps, decided by the PROTOCOL alone."""
    loaded = Protocol.load(proto)
    kept = own_sources(loaded, _all_units(proto))
    return {Path(s).name for s in kept}


def _with_roots(proto: Path, roots: tuple) -> Path:
    """Rewrite *proto* with ``own_roots``, as the skill would have written it."""
    import dataclasses
    loaded = dataclasses.replace(Protocol.load(proto), own_roots=tuple(roots))
    loaded.save(proto)
    return proto


# ── the two cases no path test can tell apart ─────────────────

def test_the_libraries_the_corpus_LINKS_are_not_converted(tmp_path):
    """The defect itself: 8 units compile, the corpus's own are converted."""
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    _with_roots(proto, ('src_overlay/Source',))

    kept = _run(proto)

    assert kept == {'main.f', 'solver.f', 'main_64.f', 'solver_64.f'}


def test_a_generated_unit_of_the_corpus_OWN_code_is_converted(tmp_path):
    """LAPACK's `*_64.f`: the corpus's own code, generated into the tree.

    The case a `corpus_root` prefix gets wrong — it drops all 3489.
    """
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    _with_roots(proto, ('src_overlay/Source',))
    assert 'main_64.f' in _run(proto)


def test_a_generated_unit_of_a_VENDORED_library_is_not(tmp_path):
    """MYSTRAN's 570: `*_64.f` made from `submodules/lapack` — the library's.

    Same shape as the case above, same directory, same suffix.  Only the
    input it was generated from separates them.
    """
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    _with_roots(proto, ('src_overlay/Source',))
    kept = _run(proto)
    assert 'dlartg_64.f' not in kept
    assert 'dlasq_64.f' not in kept


# ── the surrounding contract ──────────────────────────────────

def test_the_scope_is_the_PROTOCOLS_answer_not_the_configs(tmp_path):
    """A config that says otherwise changes nothing: the protocol decides.

    This is the whole point of moving the fact.  The old rule read
    ``corpus_root``/``overlay`` from the config and re-derived the answer;
    a config carrying a WRONG one silently rescoped the corpus.
    """
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    _with_roots(proto, ('src_overlay/Source',))
    base = _run(proto)

    # A config whose corpus_root would have chosen the vendored tree instead.
    cfg = _cfg(tmp_path, tree, proto, corpus_root='checkout/submodules',
               overlay=[['checkout/submodules', 'src_overlay/submodules']])
    resolved = resolve(cfg, project_dir=tmp_path)
    assert {Path(s).name for s in resolved['sources']} == base
    assert 'dlartg.f' not in {Path(s).name for s in resolved['sources']}


def test_a_protocol_that_declares_no_roots_keeps_every_unit(tmp_path):
    """Narrowing is a DECLARATION, never a default applied to a corpus."""
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    assert _run(proto) == {Path(p).name for p in _all_units(proto)}


def test_roots_that_match_nothing_are_refused_not_returned(tmp_path):
    """Silently converting nothing is the failure that names nothing useful."""
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    _with_roots(proto, ('somewhere/else',))
    with pytest.raises(ValueError, match='hold none of'):
        _run(proto)


def test_resolve_keeps_the_corpus_and_its_build_keeps_the_libraries(tmp_path):
    """End to end: ``sources`` narrows, the protocol stays whole."""
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    _with_roots(proto, ('src_overlay/Source',))
    cfg = resolve(_cfg(tmp_path, tree, proto), project_dir=tmp_path)

    assert {Path(s).name for s in cfg['sources']} == {
        'main.f', 'solver.f', 'main_64.f', 'solver_64.f'}
    # Every unit is still compiled into the build — the narrowing is the
    # CONVERTER's, so the reference build's own description stays whole.
    still_built = json.loads(Path(proto).read_text())
    assert len(still_built['compile_commands']) == 8
    assert {p['kind'] for p in still_built['products']} == {'archive', 'exe'}


def test_vendored_module_used_by_own_code_is_included_in_closure(tmp_path):
    """Transitive ``USE`` providers from vendored F90 modules join own_sources."""
    cap = tmp_path / 'tree'
    own = cap / 'src' / 'own_mod.f90'
    td = cap / 'vendored' / 'testdrive.f90'
    td_ver = cap / 'vendored' / 'testdrive_version.f90'
    td_consumer = cap / 'vendored' / 'td_consumer.f90'
    td_main = cap / 'vendored' / 'testdrive_main.f90'
    for f in (own, td, td_ver, td_consumer, td_main):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('module m\nend module\n')

    def entry(f: Path, *, provides=(), uses=()) -> CompileEntry:
        rel = f.relative_to(cap).with_suffix('')
        return CompileEntry(
            directory=str(f.parent),
            command=f'gfortran -c {f} -o {f.stem}.o',
            file=str(f),
            output=f'{TREE}/{rel}.o',
            stem=str(rel),
            language='fortran',
            provides=tuple(provides),
            uses=tuple(uses),
        )

    proto = Protocol(
        compilation=[
            entry(own, uses=('TestDrive',)),
            entry(td, provides=('testdrive',), uses=('testdrive_ver',)),
            entry(td_ver, provides=('testdrive_ver',)),
            entry(td_consumer, uses=('testdrive',)),
            entry(td_main),
        ],
        own_roots=('src',),
        comment='vendored F90 module closure',
    )
    proto_path = tmp_path / 'protocol.json'
    proto.save(proto_path)

    kept = _run(proto_path)
    assert kept == {
        'own_mod.f90', 'testdrive.f90', 'testdrive_version.f90',
        'td_consumer.f90',
    }
    assert 'testdrive_main.f90' not in kept
