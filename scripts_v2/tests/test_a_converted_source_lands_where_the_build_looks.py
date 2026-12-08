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
from alforce.output_layout import _owning_root, assign_dirs  # noqa: E402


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
        runtime_include=str(REPO / 'src' / 'alforce'),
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

CORPORA = sorted((REPO / 'configs').glob('f2c_*.json')) or sorted(REPO.glob('f2c_*.json'))


def _config(name: str) -> dict:
    p = REPO / 'configs' / name
    if not p.is_file():
        p = REPO / name
    cfg = json.loads(p.read_text(encoding='utf-8'))
    if cfg.get('protocol'):
        cfg['protocol'] = str(REPO / cfg['protocol'])
    cfg['_config_dir'] = REPO
    return cfg


_LAYOUT_CACHE: dict = {}
_FORTRAN_PROTO_CACHE: dict = {}


def _layout(cfg: dict):
    from scripts_v2.edd.builder_seam import layout_from_config
    key = (cfg.get('protocol', ''), cfg.get('target_dir', ''))
    lay = _LAYOUT_CACHE.get(key)
    if lay is None:
        lay = layout_from_config(cfg, target_dir=Path(cfg['target_dir']))
        orig_load = lay.load_fortran

        def _cached_load(k=key, fn=orig_load):
            if k not in _FORTRAN_PROTO_CACHE:
                _FORTRAN_PROTO_CACHE[k] = fn()
            return _FORTRAN_PROTO_CACHE[k]

        lay.load_fortran = _cached_load
        _LAYOUT_CACHE[key] = lay
    return lay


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
    # `cpp` (MYSTRAN's 243 `.c` files, or stdlib's companion `.c` files that
    # share a stem with `.F90` files) is carried through untouched, keeps its
    # capture-space `.c` path, and is not placed by this rule at all.
    converted = {e.stem for e in layout.load_fortran().compilation
                 if (e.language or 'fortran') == 'fortran'}

    capture = protocol_tree(cfg)
    generator: dict[str, str] = {}
    for e in mapping.protocol.compilation:
        if e.language != 'cpp' or not e.file.endswith('.cpp') or e.stem not in converted:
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
        if (e.language or 'fortran') != 'fortran':
            continue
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


# ── the two ways a converted file still lands where nobody looks ──────────

def test_the_mover_leaves_a_tree_root_source_where_the_emitter_wrote_it(tmp_path):
    """The emitter writes FLAT for a source at its tree's root; the mover
    must therefore be given ``assign_dirs``'s answer for it, not
    ``final_dirs``'s.

    The two differ ONLY at the root (``''`` vs the root's own NAME), which is
    why the error is invisible everywhere else: the mover's ``dst`` becomes
    ``cpp_candidates/<rootname>/u.cpp``, the file EXISTS at ``cpp_candidates/
    u.cpp``, and the move succeeds -- away from the one place the build looks.
    Measured on 018-arpack-ng and 015-wannier90, whose root-level sources are
    exactly this shape.
    """
    import convert_project

    tree = tmp_path / 'tree'
    nested = tree / 'sub'
    nested.mkdir(parents=True)
    at_root = tree / 'u.f'                 # at the tree ROOT -> flat ``''``
    (tree / 'v.f').write_text('      subroutine s\n      end\n')
    (nested / 'w.f').write_text('      subroutine s\n      end\n')
    at_root.write_text('      subroutine s\n      end\n')

    out = tmp_path / 'cpp_candidates'
    out.mkdir()
    # The flat output a repair path is for: the nested one really is misplaced.
    for n in ('u.cpp', 'v.cpp', 'w.cpp'):
        (out / n).write_text('// placeholder\n')

    mover_map = convert_project.placement_dirs([at_root, tree / 'v.f',
                                                nested / 'w.f'], [tree])
    assert mover_map[at_root.resolve()] == '', (
        f'the mover must be given the emitter\'s answer for a root source; '
        f'got {mover_map[at_root.resolve()]!r}')

    convert_project.organize_pipeline_output(out, mover_map)

    assert (out / 'u.cpp').is_file(), (
        'a source at the tree root is written flat and must STAY flat -- the '
        'mover moved it to ' + str(sorted(p.name for p in out.rglob("u.cpp"))))
    assert (out / 'v.cpp').is_file(), 'v.f is also at the root: it must stay'
    assert (out / 'sub' / 'w.cpp').is_file(), (
        'a genuinely misplaced nested file must still be repaired')
    assert not (out / 'tree').exists(), (
        'nothing may be moved below a directory named after the root')


def test_the_fallback_step_is_told_the_tree_roots(tmp_path):
    """``transpile`` is spelled its roots; ``fallback`` was not.

    A fallback stub is the output of a source that FAILED, so it is placed by
    the same rule as a converted one.  Without the roots, ``_rel_output_path``
    falls back to the flat answer and the stub lands at the output ROOT.
    """
    from alforce.pipeline import _build_step_cmd

    cmd = _build_step_cmd('fallback', 'src/alforce/steps/step_fallback.py',
                          work_dir=str(tmp_path / 'work'),
                          paths=None, config_path=None,
                          output_dir=str(tmp_path / 'out'),
                          include_dirs=None, fc='gfortran',
                          int8=False, real8=False, fno_automatic=False,
                          finit_local_zero=False, inplace=False, force=False,
                          tree_roots=['/tree/root'])
    assert '--tree-root' in cmd, (
        f'fallback must be told the tree roots; got {cmd}')
    assert '/tree/root' in cmd, (
        f'the root VALUE must reach the step; got {cmd}')


def test_a_failed_sources_stub_lands_below_its_own_tree(tmp_path, monkeypatch):
    """End to end through the step's own entry point.

    Measured on 017-toml-f: the stubs for ``test/unit/build.f`` and
    ``src/tomlf/ser.f`` were written to ``cpp_candidates/{build,ser}.cpp``
    while the build names ``cpp_candidates/test/unit/build.cpp`` and
    ``cpp_candidates/src/tomlf/ser.cpp``.
    """
    import sys

    from alforce.steps import step_fallback

    tree = tmp_path / 'tree'
    unit = tree / 'test' / 'unit'
    unit.mkdir(parents=True)
    src = unit / 'build.f'
    src.write_text('      subroutine build\n      end\n')
    at_root = tree / 'top.f'
    at_root.write_text('      subroutine top\n      end\n')

    work = tmp_path / 'work'
    work.mkdir()
    (work / 'parse.json').write_text(json.dumps({'files': [
        {'id': 'build', 'status': 'error', 'source_path': str(src),
         'errors': ['synthetic']},
        {'id': 'top', 'status': 'error', 'source_path': str(at_root),
         'errors': ['synthetic']},
    ]}))
    (work / 'survey.json').write_text(json.dumps({'files': []}))

    out = tmp_path / 'cpp_candidates'
    monkeypatch.setattr(sys, 'argv', [
        'step_fallback.py', '--work-dir', str(work),
        '--output-dir', str(out), '--tree-root', str(tree)])
    step_fallback.main()

    assert (out / 'test' / 'unit' / 'build.cpp').is_file(), (
        'the stub keeps the source\'s path below its tree root; found '
        + str(sorted(str(p.relative_to(out)) for p in out.rglob('build.cpp'))))
    assert (out / 'top.cpp').is_file(), (
        'a source at the tree root stays flat')
    assert not (out / 'build.cpp').exists(), (
        'the stub must NOT land at the output root')
