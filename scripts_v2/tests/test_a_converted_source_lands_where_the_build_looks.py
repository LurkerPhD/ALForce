"""The converter's write path and the build's read path are ONE answer.

A ``.cpp`` is written under the conversion root at the source's path below
the root of its own tree, and the generated ``CMakeLists.txt`` names it by
the same rule.  Both sides measure from tree roots, so both sides have to
measure from the SAME roots — and the roots are not the same thing as the
tree being built into.

The shape that separates them, and the one this file exists to cross:

* a LAYERED root — an overlay directory (``src_overlay``) sits BETWEEN the
  tree root and the sources, so the owning root is the overlay and not the
  tree; and
* the protocol's paths are recorded in the tree the protocol was captured
  from, while the build happens in a different tree.

MYSTRAN is both at once.  Its protocol was captured from ``origin_release``
(the sources are ``origin_release/src_overlay/...``) and a build is made in
``curr``.  A mapping that resolves those paths in the build tree finds them
under no root at all, and ``src/output_layout.assign_dirs`` then answers
with the source's last directory component — so the whole corpus is placed
one to three levels too high while looking entirely well-formed.

Measured before this was fixed: 3106 of MYSTRAN's 3106 converted units
named a file the build could not find, and CMake reported it as three
missing sources plus "No SOURCES given to target", because it names the
first missing file per target and stops.

The existing tests could not fail on this, which is why it shipped: the
single-root, ``${TREE}``-anchored fixture in
``test_protocol_variant_is_a_table_driven_mapping`` has the wrong rule
produce the right answer, and ``test_output_layout_tree_roots`` only ever
asks the CONVERTER's side.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / '.github' / 'skills' / 'convert' / 'scripts'))

from alcorpora.private_protocol import TREE, expand_tree  # noqa: E402
from src.output_layout import _owning_root, assign_dirs  # noqa: E402


# ── the shape, synthesised: a layered root + capture-space paths ──────────

def _layered_corpus(tmp_path: Path):
    """A capture tree whose sources sit under an overlay directory.

    ``cap/src_overlay/...``, with the build tree somewhere else entirely —
    the MYSTRAN shape, small enough to reason about.
    """
    cap = tmp_path / 'cap'
    (cap / '_build').mkdir(parents=True)
    nested = cap / 'src_overlay' / 'Source' / 'EMG' / 'EMG1'
    flat = cap / 'src_overlay' / 'submodules' / 'lapack' / 'BLAS' / 'SRC'
    for d in (nested, flat):
        d.mkdir(parents=True)
    a = nested / 'a.f'
    b = flat / 'idamax.f'
    for p in (a, b):
        p.write_text('      subroutine s\n      end\n')

    def entry(path: Path, stem: str) -> dict:
        return {
            'directory': str(cap / '_build'),
            'command': f'gfortran -c {path} -o {path}.o',
            'file': str(path),
            'output': str(path) + '.o',
            'stem': stem,
            'provides': (),
            'uses': (),
            'variant': 'fortran',
            'preprocess': '',
        }

    protocol = tmp_path / 'protocol_fortran.json'
    protocol.write_text(json.dumps({
        'protocol_version': 1,
        'compilation': [entry(a, 'src_overlay/Source/EMG/EMG1/a'),
                        entry(b, 'src_overlay/submodules/lapack/BLAS/SRC/idamax')],
        'products': [],
    }))
    return cap, protocol


def _deployment(tmp_path: Path, cap: Path, protocol: Path):
    from scripts_v2.protocol_variant import Deployment
    return Deployment(
        tree=tmp_path / 'build',
        cpp_root=f'{TREE}/cpp_candidates',
        runtime_include=str(REPO / 'src'),
        capture_tree=str(cap),
        protocol_path=str(protocol),
    )


def test_a_layered_root_survives_into_the_placement(tmp_path):
    """The overlay is the root, so it must neither appear in the placed path
    nor be stripped from it.

    Both failure directions are wrong in the same way: rooting at the tree
    keeps ``src_overlay/`` (one level too deep), and rooting at the build
    tree owns nothing and falls back to the last component (two levels too
    high, ``EMG1/a.cpp``).
    """
    from scripts_v2.protocol_variant import converted_source_for

    cap, protocol = _layered_corpus(tmp_path)
    dep = _deployment(tmp_path, cap, protocol)

    nested = converted_source_for(f'{cap}/src_overlay/Source/EMG/EMG1/a.f', dep)
    flat = converted_source_for(
        f'{cap}/src_overlay/submodules/lapack/BLAS/SRC/idamax.f', dep)

    assert nested == f'{TREE}/cpp_candidates/Source/EMG/EMG1/a.cpp', nested
    assert flat == (f'{TREE}/cpp_candidates'
                    f'/submodules/lapack/BLAS/SRC/idamax.cpp'), flat
    # The two spellings the wrong roots produced, named so a regression
    # cannot come back looking like either of them.  Spelled against the
    # conversion root: the correct answers do end in `/EMG1/a.cpp` and
    # `/SRC/idamax.cpp`, so only the full stem below the root tells them
    # apart.
    assert '/Source/EMG/EMG1/' in nested, nested
    assert not nested.endswith('/cpp_candidates/EMG1/a.cpp'), nested
    assert not nested.endswith('/cpp_candidates/src_overlay/'
                               'Source/EMG/EMG1/a.cpp'), nested
    assert not flat.endswith('/cpp_candidates/SRC/idamax.cpp'), flat
    assert not flat.endswith('/cpp_candidates/src_overlay/'
                             'submodules/lapack/BLAS/SRC/idamax.cpp'), flat


def test_a_source_and_its_roots_are_measured_in_one_space(tmp_path):
    """Not an implementation detail: it is the whole defect.

    Resolving the protocol's paths in the build tree while measuring them
    against capture roots (or the reverse) leaves every source owned by no
    root — which is SILENT, because ``assign_dirs`` has a documented
    fallback for exactly that case.
    """
    from scripts_v2.protocol_variant import _abs_source

    cap, protocol = _layered_corpus(tmp_path)
    dep = _deployment(tmp_path, cap, protocol)
    src = Path(_abs_source(f'{cap}/src_overlay/Source/EMG/EMG1/a.f',
                           str(cap / '_build'), dep, tree=str(cap)))

    assert assign_dirs([src], dep.placement_roots())[src] == 'Source/EMG/EMG1'

    # ...and the fallback is what answers when the spaces disagree, which is
    # the pre-fix behaviour this pins as WRONG.
    assert assign_dirs([src], [str(dep.tree)])[src] == 'EMG1', (
        'the no-root fallback is meant to answer with the last component — '
        'if that changed, the defect this stands for moved')


def test_the_roots_come_from_the_protocol_not_the_config(tmp_path):
    """A declared root list is the bug class, so there is no key to declare.

    ``corpus_root`` is an input the build and the converter had to agree on
    by hand, and it drifted (measured on NASTRAN-95, and again on MYSTRAN,
    whose declared ``corpus_root`` names trees none of its 3349 protocol
    entries live in).
    """
    cap, protocol = _layered_corpus(tmp_path)
    dep = _deployment(tmp_path, cap, protocol)

    roots = dep.placement_roots()
    assert str(cap / 'src_overlay') in roots, roots
    assert str(dep.tree) not in roots, (
        'the build tree is not a root of the protocol the sources were '
        f'recorded in; got {roots}')


# ── the contract, against the real corpora ───────────────────────────────

CORPORA = sorted(REPO.glob('f2c_*.json'))


def _config(name: str) -> dict:
    cfg = json.loads((REPO / name).read_text(encoding='utf-8'))
    if cfg.get('protocol'):
        cfg['protocol'] = str(REPO / cfg['protocol'])
    cfg['_config_dir'] = REPO
    return cfg


def _layout(cfg: dict):
    from scripts_v2.edd.builder_seam import layout_from_config
    return layout_from_config(cfg, target_dir=Path(cfg['target_dir']))


def _protocol_there(cfg: dict) -> bool:
    return Path(cfg.get('protocol', '')).is_file()


@pytest.mark.parametrize('path', CORPORA, ids=lambda p: p.stem)
def test_the_build_and_the_converter_place_every_unit_the_same_way(path):
    """The regression, per corpus: one unit, one directory, both sides.

    This is the check that was missing.  It is tree-INDEPENDENT — a path
    relative to its own root is the same relative path in either tree — so
    it needs no build tree on disk and cannot be fooled by one that happens
    to be purged or empty.

    Keyed by the protocol's stem, which is unique per entry, so the two are
    compared per unit and not per basename (LAPACK's ``xerbla_64`` exists in
    twenty products, in different directories).
    """
    from scripts_v2.build_plan import protocol_tree, resolve
    from scripts_v2.protocol_variant import to_cpp

    cfg = _config(path.name)
    if not _protocol_there(cfg):
        pytest.skip(f'{path.name}: protocol not extracted in this checkout')

    plan = resolve(dict(cfg), REPO)
    converter = {str(k): v for k, v in plan['source_to_dir'].items()}

    layout = _layout(cfg)
    build_curr = Path(cfg['target_dir']) / 'curr'
    mapping = to_cpp(layout.load_fortran(), layout.driver_pair,
                     layout.deployment(build_curr))
    root = expand_tree(layout.cpp_root, build_curr)

    # Only the units that are CONVERTED: a protocol entry that was already
    # `cpp` (MYSTRAN's 243 `.c` files) is carried through untouched, keeps
    # its capture-space path, and is not placed by this rule at all.
    converted = {e.stem for e in layout.load_fortran().compilation
                 if (e.language or 'fortran') == 'fortran'}

    capture = protocol_tree(cfg)
    generator: dict[str, str] = {}
    for e in mapping.protocol.compilation:
        if e.language != 'cpp' or e.stem not in converted:
            continue
        placed = expand_tree(e.file, build_curr) if e.file.startswith(TREE) \
            else e.file
        assert placed.startswith(root + '/'), (
            f'{e.stem}: placed outside the conversion root {root}: {placed}')
        parent = str(Path(placed[len(root) + 1:]).parent)
        generator[e.stem] = '' if parent == '.' else parent

    # The converter's own key for the same entry: the source as the protocol
    # reader spells it — which is the identity the placement rests on.
    source_of = {}
    for e in layout.load_fortran().compilation:
        source_of[e.stem] = (expand_tree(e.file, capture)
                             if e.file.startswith(TREE) else e.file)

    assert generator, f'{path.name}: the mapping placed nothing'
    disagree = {stem: (converter.get(source_of[stem], '<not a plan source>'),
                       dir_)
                for stem, dir_ in generator.items()
                if converter.get(source_of[stem]) not in (None, dir_)}
    assert not disagree, (
        f'{path.name}: {len(disagree)} of {len(generator)} unit(s) placed two '
        f'ways — the build looks where the converter did not write, e.g. '
        f'{sorted(disagree.items())[:3]}')


@pytest.mark.parametrize('path', CORPORA, ids=lambda p: p.stem)
def test_no_unit_of_a_protocol_corpus_falls_back_to_its_last_component(path):
    """A fallback hit is the signature of the defect, so it is asserted away.

    ``assign_dirs`` answers with ``s.parent.name`` for a source under no
    known root.  That is the right answer only when nothing says where its
    tree begins; for a corpus described by a protocol, something does.
    """
    from scripts_v2.protocol_variant import _abs_source

    cfg = _config(path.name)
    if not _protocol_there(cfg):
        pytest.skip(f'{path.name}: protocol not extracted in this checkout')

    dep = _layout(cfg).deployment(Path(cfg['target_dir']) / 'curr')
    roots = [Path(r).resolve() for r in dep.placement_roots()]

    unowned = []
    for e in _layout(cfg).load_fortran().compilation:
        if (e.language or 'fortran') != 'fortran':
            continue
        src = _abs_source(e.file, e.directory, dep, tree=dep.capture_tree)
        if _owning_root(Path(src).resolve(), roots) is None:
            unowned.append(e.stem)
    assert not unowned, (
        f'{path.name}: {len(unowned)} unit(s) under no known root, so the '
        f'placement rule fell back to the last directory component; e.g. '
        f'{unowned[:3]}')
