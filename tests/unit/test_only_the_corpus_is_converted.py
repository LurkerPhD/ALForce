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

A ``corpus_root`` PREFIX keeps ZERO of MYSTRAN's 3106 (its units are spelled
through the overlay) and wrongly drops all 3489 of LAPACK's own.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.build_plan import corpus_source_root, own_sources, resolve
from src.private_protocol import TREE, CompileEntry, Product, Protocol


def _tree(tmp_path: Path):
    """A vendored corpus: own sources, a third-party library, an overlay.

    The build GENERATES a suffixed unit from each side, which is the shape
    that makes a path test wrong: both land in the build tree.
    """
    layout = {'checkout/Source': ('main.f', 'solver.f'),
              'checkout/submodules/lapack/SRC': ('dlartg.f', 'dlasq.f')}
    for rel, files in layout.items():
        d = tmp_path / rel
        d.mkdir(parents=True)
        for n in files:
            (d / n).write_text('      subroutine s\n      end\n')
    # The reference build copies both into its own tree; the protocol's
    # spelling is measured from THERE, not from the checkout.
    tree = tmp_path / 'build'
    cap = tree / 'origin_release' / 'src_overlay'
    own, third = cap / 'Source', cap / 'submodules' / 'lapack' / 'SRC'
    own.mkdir(parents=True)
    third.mkdir(parents=True)
    gen_own, gen_third = cap / 'gen_own', cap / 'gen_third'
    gen_own.mkdir()
    gen_third.mkdir()
    for d, files in ((own, layout['checkout/Source']),
                     (third, layout['checkout/submodules/lapack/SRC'])):
        for n in files:
            (d / n).write_text('      subroutine s\n      end\n')
    return tree, own, third, gen_own, gen_third


def _protocol(path: Path, own, third, gen_own, gen_third) -> Path:
    def entry(f: Path) -> CompileEntry:
        return CompileEntry(directory=str(f.parent),
                            command=f'gfortran -c {f} -o {f.stem}.o',
                            file=str(f), output=f'{TREE}/{f.stem}.o',
                            stem=str(f.with_suffix('')), variant='fortran')

    generated = []
    for src_dir, out_dir, name in ((own, gen_own, 'ZOWNER'),
                                   (third, gen_third, 'ZVEND')):
        for f in sorted(p.name for p in src_dir.iterdir()):
            out = out_dir / f'{Path(f).stem}{name}_64.f'
            out.write_text('      subroutine s\n      end\n')
            generated.append({
                'output': str(out),
                'command': f'cmake -P GenerateSuffixedSource.cmake {src_dir / f}',
                'depends': [str(src_dir / f),
                            str(src_dir.parent / 'CMAKE'
                                / 'GenerateSuffixedSource.cmake')],
            })

    proto = Protocol(
        compilation=[entry(own / n) for n in ('main.f', 'solver.f')]
                    + [entry(third / n) for n in ('dlartg.f', 'dlasq.f')]
                    + [entry(gen_own / n) for n in sorted(
                        p.name for p in gen_own.iterdir())]
                    + [entry(gen_third / n) for n in sorted(
                        p.name for p in gen_third.iterdir())],
        # The boundary the build itself draws: the third-party units are
        # ARCHIVE members, the corpus's own are EXECUTABLE objects.
        products=[
            Product(output=f'{TREE}/Binaries/lapack/lib/liblapack.a',
                    kind='archive',
                    members=tuple(str(third / n) for n in ('dlartg.f',
                                                           'dlasq.f'))),
            Product(output=f'{TREE}/Binaries/mystran', kind='exe',
                    objects=tuple(str(own / n) for n in ('main.f',
                                                         'solver.f'))),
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
        'corpus_root': 'checkout/Source',
        'overlay': [['checkout/Source', 'src_overlay/Source'],
                    ['checkout/submodules', 'src_overlay/submodules']],
        '_config_dir': tmp_path,
    }
    cfg.update(over)
    return cfg


def _all_units(proto: Path, tree: Path) -> list[Path]:
    """Every unit the protocol compiles, as absolute paths."""
    p = json.loads(Path(proto).read_text())
    return [Path(e['file']) for e in p['compilation']]


def _run(cfg: dict, proto: Path, tree: Path):
    p = json.loads(Path(proto).read_text())
    return own_sources(cfg, _all_units(proto, tree), p['generated_inputs'])


def _names(paths) -> set[str]:
    return {Path(p).name for p in paths}


# ── the two cases a path test cannot tell apart ───────────────

def test_the_libraries_the_corpus_LINKS_are_not_converted(tmp_path):
    """The defect itself: 8 units compile, only the corpus's 2 (+ its own
    generated unit) are converted."""
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    cfg = _cfg(tmp_path, tree, proto)

    kept = _names(_run(cfg, proto, tree))

    assert kept == {'main.f', 'solver.f', 'mainZOWNER_64.f',
                    'solverZOWNER_64.f'}
    assert not any('submodules' in str(p)
                   for p in _run(cfg, proto, tree))


def test_a_generated_unit_of_the_corpus_OWN_code_is_converted(tmp_path):
    """LAPACK's `*_64.f`: the corpus's own code, generated into the tree.

    This is the case a `corpus_root` prefix gets wrong — it drops all 3489.
    """
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    kept = _names(_run(_cfg(tmp_path, tree, proto), proto, tree))
    assert 'mainZOWNER_64.f' in kept


def test_a_generated_unit_of_a_VENDORED_library_is_not(tmp_path):
    """MYSTRAN's 570: `*_64.f` made from `submodules/lapack` — the library's.

    Same shape as the case above, same directory, same suffix.  Only the
    input it was generated from separates them.
    """
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    kept = _names(_run(_cfg(tmp_path, tree, proto), proto, tree))
    assert 'dlartgZVEND_64.f' not in kept
    assert 'dlasqZVEND_64.f' not in kept


# ── the surrounding contract ──────────────────────────────────

def test_the_scope_is_the_configs_corpus_root_in_the_PROTOCOLS_tree(tmp_path):
    """The mapping is the overlay's, not a literal path compare.

    MYSTRAN's protocol spells its own sources ``src_overlay/Source/...`` even
    though the config's ``corpus_root`` says ``benchmarks/MYSTRAN/Source``.
    Matching the literal string keeps ZERO of 3106 — measured, that is what a
    naive rule does — so the root must be mapped through the overlay first.
    """
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    cfg = _cfg(tmp_path, tree, proto)
    assert corpus_source_root(cfg) == own.resolve()


def test_a_corpus_that_declares_no_root_keeps_its_whole_protocol(tmp_path):
    """Narrowing is a corpus's declaration, never a default applied to it."""
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    cfg = _cfg(tmp_path, tree, proto)
    del cfg['corpus_root']
    units = _all_units(proto, tree)
    assert _run(cfg, proto, tree) == units


def test_a_root_that_matches_nothing_is_refused_not_returned(tmp_path):
    """Silently converting nothing is the failure that names nothing useful."""
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    cfg = _cfg(tmp_path, tree, proto, corpus_root='checkout/Moved')
    with pytest.raises(ValueError, match='holds none of'):
        _run(cfg, proto, tree)


def test_resolve_keeps_the_corpus_and_its_build_keeps_the_libraries(tmp_path):
    """End to end: ``sources`` narrows, the protocol does not."""
    tree, own, third, gen_own, gen_third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third, gen_own, gen_third)
    cfg = resolve(_cfg(tmp_path, tree, proto), project_dir=tmp_path)

    assert _names(cfg['sources']) == {'main.f', 'solver.f',
                                      'mainZOWNER_64.f', 'solverZOWNER_64.f'}
    # Every unit is still compiled into the build — the narrowing is the
    # CONVERTER's, so the reference build's own description stays whole.
    still_built = json.loads(Path(proto).read_text())
    assert len(still_built['compilation']) == 8
    assert {p['kind'] for p in still_built['products']} == {'archive', 'exe'}
