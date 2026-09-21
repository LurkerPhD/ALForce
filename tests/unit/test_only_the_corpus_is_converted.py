"""Only the corpus's OWN units are converted — not the libraries it links.

A corpus is vendored together with the third-party libraries its build links.
MYSTRAN ships ``submodules/{lapack,BLAS,superlu,metis,GKlib}`` beside its own
``Source/``, and its reference build compiles every one of those into an
ARCHIVE product (``Binaries/lapack/lib/liblapack.a``, ...) that the corpus's
own executable then links.  That is the normal arrangement: LAPACK is built
into a library and MYSTRAN links it; MYSTRAN never compiles LAPACK's source
as its own.

The protocol records those units anyway, and it must — they are what the
reference build RUNS, and dropping them would make the protocol an unfaithful
capture whose rebuild-from-protocol proof no longer reproduces the build it
was taken from.  What must not follow is CONVERTING them.

What that cost, measured on MYSTRAN: the conversion set went from the
corpus's 1964 own units to all 3106, and LAPACK's ``dp``
(``la_constants.f90``, ``kind(1.d0)``) collided by name with MYSTRAN's own
``dp`` (``LSQ_MYSTRAN.f90``, ``SELECTED_REAL_KIND(12,60)``) in a name-keyed
constant table — so ``real(wp)`` came out ``f2c_r4`` and TEST 4's
``dlartg`` returned ``r=0``.  The collision is not reachable once the
vendored LAPACK is not converted, because MYSTRAN's own ``Source/`` has
exactly one ``dp`` declarer and no ``real(dp)``/``real(wp)`` selector at all
outside ``submodules/``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.build_plan import corpus_source_root, own_sources, resolve
from src.private_protocol import TREE, CompileEntry, Product, Protocol


def _tree(tmp_path: Path):
    """A vendored corpus: own sources, a third-party library, an overlay."""
    checkout = tmp_path / 'checkout'
    names = {'Source': ('main.f', 'solver.f'),
             'submodules/lapack/SRC': ('dlartg.f', 'dlasq.f')}
    for rel, files in names.items():
        d = checkout / rel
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
    for d, files in ((own, names['Source']),
                     (third, names['submodules/lapack/SRC'])):
        for n in files:
            (d / n).write_text('      subroutine s\n      end\n')
    return tree, own, third


def _protocol(path: Path, own: Path, third: Path) -> Path:
    def entry(f: Path) -> CompileEntry:
        return CompileEntry(directory=str(f.parent),
                            command=f'gfortran -c {f} -o {f.stem}.o',
                            file=str(f), output=f'{TREE}/{f.stem}.o',
                            stem=str(f.with_suffix('')), variant='fortran')
    proto = Protocol(
        compilation=[entry(own / n) for n in ('main.f', 'solver.f')]
                    + [entry(third / n) for n in ('dlartg.f', 'dlasq.f')],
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


def test_the_libraries_the_corpus_LINKS_are_not_converted(tmp_path):
    """The defect itself: 4 units compile, only the corpus's 2 are converted."""
    tree, own, third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third)
    cfg = _cfg(tmp_path, tree, proto)

    all_units = sorted(str(p) for p in own.iterdir()) + \
        sorted(str(p) for p in third.iterdir())
    kept = [str(p) for p in own_sources(cfg, all_units)]

    assert sorted(kept) == sorted(str(own / n) for n in
                                  ('main.f', 'solver.f'))
    assert not any('submodules' in k for k in kept)


def test_the_scope_is_the_configs_corpus_root_in_the_PROTOCOLS_tree(tmp_path):
    """The mapping is the overlay's, not a literal path compare.

    MYSTRAN's protocol spells its own sources ``src_overlay/Source/...`` even
    though the config's ``corpus_root`` says ``benchmarks/MYSTRAN/Source``.
    Matching the literal string keeps ZERO of 3106 — measured, that is what a
    naive rule does — so the root must be mapped through the overlay first.
    """
    tree, own, third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third)
    cfg = _cfg(tmp_path, tree, proto)
    assert corpus_source_root(cfg) == own.resolve()


def test_a_corpus_that_declares_no_root_keeps_its_whole_protocol(tmp_path):
    """Narrowing is a corpus's declaration, never a default applied to it."""
    tree, own, third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third)
    cfg = _cfg(tmp_path, tree, proto)
    del cfg['corpus_root']
    units = [str(p) for p in own.iterdir()] + [str(p) for p in third.iterdir()]
    assert sorted(str(p) for p in own_sources(cfg, units)) == sorted(units)


def test_a_root_that_matches_nothing_is_refused_not_returned(tmp_path):
    """Silently converting nothing is the failure that names nothing useful."""
    tree, own, third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third)
    cfg = _cfg(tmp_path, tree, proto, corpus_root='checkout/Moved')
    units = [str(p) for p in own.iterdir()]
    with pytest.raises(ValueError, match='holds none of'):
        own_sources(cfg, units)


def test_resolve_keeps_the_corpus_and_its_build_keeps_the_libraries(tmp_path):
    """End to end: ``sources`` narrows, the protocol does not."""
    tree, own, third = _tree(tmp_path)
    proto = _protocol(tmp_path, own, third)
    cfg = resolve(_cfg(tmp_path, tree, proto), project_dir=tmp_path)

    assert len(cfg['sources']) == 2
    assert all('submodules' not in str(s) for s in cfg['sources'])
    # Every unit is still compiled into the build — the narrowing is the
    # CONVERTER's, so the reference build's own description stays whole.
    still_built = json.loads(Path(proto).read_text())
    assert len(still_built['compilation']) == 4
    assert {p['kind'] for p in still_built['products']} == {'archive', 'exe'}
