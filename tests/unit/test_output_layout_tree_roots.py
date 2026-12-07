"""The output layout is one rule: a file's path below its own tree's root.

Every consumer of the layout — the emitter that writes the file, the driver
that names the state key, and the pass that spells a callee's ``#include`` —
must reach the same directory, or a file lands where nobody looks.

These tests build the trees they assert on.  A corpus checkout is not an
input: ``benchmarks/`` and ``build_*/`` are both git-ignored, so a test that
reads one is not runnable from a fresh checkout and its skip turns "the
corpus is absent" into a pass.  Each tree below is a minimal reproduction of
the SHAPE the rule was measured on, and the corpus numbers the fixtures are
cut down from are quoted as the history that motivates the rule, never read
as a value.

What the defect was is still the point: the rule used to be
``src.parent.name`` (the last directory component), which is exactly right
for a one-component tree and silently lossy for anything deeper.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from alforce.output_layout import (  # noqa: E402
    assign_dirs, final_dirs, find_repo_root, roots_from_compile_commands, stem_key,
)
from scripts_v2.build_plan import roots_from_config  # noqa: E402


# ── building a tree to assert on ──────────────────────────────────────────

def _fortran(path: Path) -> Path:
    """A source at *path*, with the least that makes it one.

    The layout rule reads PATHS only — no file's content enters it — so the
    body is here to keep the fixture a real tree rather than to be compiled.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'      SUBROUTINE {path.stem.upper()}\n      END\n')
    return path


def _protocol(tmp_path: Path, entries: list[dict],
              name: str = 'protocol_fortran.json') -> Path:
    """A corpus's private protocol holding *entries*.

    A protocol is a compile-database SUPERSET — the same ``compilation``
    array under a versioned object — so every test here exercises the reader
    the pipeline actually uses, not a hand-made dictionary.
    """
    proto = tmp_path / name
    proto.write_text(json.dumps({'protocol_version': 1,
                                 'compilation': entries, 'products': []}))
    return proto


# ── the rule, on synthetic trees ──────────────────────────────────────────

def test_a_one_component_tree_keeps_the_last_directory(tmp_path):
    """A flat corpus is unaffected — this is why the old rule looked right."""
    root = tmp_path / 'src'
    (root / 'mis').mkdir(parents=True)
    a = root / 'mis' / 'a.f'
    a.write_text('')
    assert assign_dirs([a], [root]) == {a.resolve(): 'mis'}


def test_a_nested_tree_keeps_the_whole_relative_path(tmp_path):
    """The component the old rule dropped is the whole point."""
    root = tmp_path / 'Source'
    (root / 'EMG' / 'EMG1').mkdir(parents=True)
    a = root / 'EMG' / 'EMG1' / 'x.f90'
    a.write_text('')
    assert assign_dirs([a], [root]) == {a.resolve(): 'EMG/EMG1'}


def test_generated_include_addresses_the_written_header(tmp_path):
    root = tmp_path / 'corpus'
    library = root / 'Source' / 'library' / 'values.f90'
    consumer = root / 'Source' / 'client' / 'consumer.f90'
    library.parent.mkdir(parents=True)
    consumer.parent.mkdir(parents=True)
    library.write_text('module values\ninteger :: value = 42\nend module\n')
    consumer.write_text(
        'program consumer\nuse values, only: value\nprint *, value\nend program\n'
    )
    output = tmp_path / 'generated'
    import os
    env = {**os.environ, 'PYTHONPATH': str(REPO / 'src')}
    result = subprocess.run(
        [sys.executable, '-m', 'alforce.pipeline', '--fc', 'gfortran',
         '--tree-root', str(root), '--output-dir', str(output),
         str(library), str(consumer)],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (output / 'Source/library/values.h').is_file()
    generated = (output / 'Source/client/consumer.cpp').read_text()
    assert '#include "Source/library/values.h"' in generated


def test_native_module_does_not_change_the_generated_header_root(tmp_path):
    translated = tmp_path / 'project' / 'translated'
    translated.mkdir(parents=True)
    library = translated / 'values.f90'
    consumer = translated / 'consumer.f90'
    native = translated.parent / 'native.f90'
    library.write_text('module values\ninteger :: value = 42\nend module\n')
    consumer.write_text(
        'program consumer\nuse values, only: value\n'
        'use native_values, only: offset\nprint *, value + offset\nend program\n'
    )
    native.write_text('module native_values\ninteger, parameter :: offset = 8\nend module\n')
    output = tmp_path / 'generated'
    import os
    env = {**os.environ, 'PYTHONPATH': str(REPO / 'src')}
    result = subprocess.run(
        [sys.executable, '-m', 'alforce.pipeline', '--fc', 'gfortran',
         '--output-dir', str(output), str(library), str(consumer)],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (output / 'values.h').is_file()
    generated = (output / 'consumer.cpp').read_text()
    assert '#include "values.h"' in generated
    assert '+ 8' in generated
    assert not (output / 'native.cpp').exists()


def test_write_output_files_falls_back_to_root_for_unmapped_source(tmp_path):
    from alforce.steps.step6_transpile import _write_output_files

    out_dir = tmp_path / 'out'
    out_dir.mkdir()
    src_path = str(tmp_path / 'extra.f90')
    emitted = {src_path: {'cpp': '// cpp\n', 'h': '// h\n'}}
    result_files, outputs = _write_output_files(
        emitted, False, {}, str(out_dir), set(), {},
    )
    assert len(result_files) == 1
    assert (out_dir / 'extra.cpp').is_file()
    assert (out_dir / 'extra.h').is_file()
    assert str(out_dir / 'extra.cpp') in outputs


def test_create_full_pipeline_honors_ctx_tree_roots(tmp_path):
    from alforce.passes.infrastructure import PassContext
    from alforce.passes.pipeline_def import create_full_pipeline
    from tests.unit._helpers import parse_file_entry
    root = tmp_path / 'corpus'
    library = root / 'Source' / 'library' / 'values.f90'
    consumer = root / 'Source' / 'client' / 'consumer.f90'
    library.parent.mkdir(parents=True)
    consumer.parent.mkdir(parents=True)
    library.write_text('module values\ninteger :: value = 42\nend module\n')
    consumer.write_text(
        'program consumer\nuse values, only: value\nprint *, value\nend program\n'
    )

    files = []
    for path in (library, consumer):
        parsed = parse_file_entry(
            {'id': path.stem, 'path': str(path), 'flags': {}},
            [str(root)],
            'gfortran',
        )
        assert parsed['status'] == 'ok', parsed.get('errors')
        files.append(parsed)

    ctx = PassContext.from_config({
        'int_width': 4,
        'real_width': 4,
        'name_suffix': '_',
        'fortran_compiler': 'gfortran',
        'saveall': False,
    })
    ctx.tree_roots = [str(root)]
    res = create_full_pipeline().run(ctx, {'step': 'parse', 'files': files}, fail_fast=False)
    assert res.ok, res.diagnostics.errors()
    consumer_tu = next(tu for tu in ctx._cpp_units if tu.source_path == str(consumer))
    assert 'Source/library/values.h' in consumer_tu.cpp_includes


def test_a_file_at_the_root_is_flat(tmp_path):
    root = tmp_path / 'src'
    root.mkdir()
    a = root / 'u.f'
    a.write_text('')
    assert assign_dirs([a], [root]) == {a.resolve(): ''}
    # final_dirs names it after the root itself, which is what a state key
    # and the cpp_candidates layout use.
    assert final_dirs([a], [root]) == {a: 'src'}


def test_two_same_named_files_keep_their_own_directories(tmp_path):
    """Two sources, one basename — the case the flat rule lost outright."""
    root = tmp_path / 'corpus'
    for sub in ('TESTING/LIN', 'TESTING/EIG'):
        (root / sub).mkdir(parents=True)
        (root / sub / 'chkxer.f').write_text('')
    lin = root / 'TESTING' / 'LIN' / 'chkxer.f'
    eig = root / 'TESTING' / 'EIG' / 'chkxer.f'

    dirs = assign_dirs([lin, eig], [root])
    assert dirs[lin.resolve()] == 'TESTING/LIN'
    assert dirs[eig.resolve()] == 'TESTING/EIG'
    assert stem_key(lin, dirs) != stem_key(eig, dirs)


def test_the_longest_matching_root_owns_the_file(tmp_path):
    """A generated mirror lives in a second tree; its own root must win.

    LAPACK converts both the corpus and a build tree that holds a generated
    `_64` mirror of every source.  Rooting a mirror at the corpus would strip
    the directories the build that reads it actually has.
    """
    corpus = tmp_path / 'benchmarks' / 'lapack'
    build = tmp_path / 'build_lapack'
    (corpus / 'TESTING' / 'LIN').mkdir(parents=True)
    (build / 'TESTING' / 'LIN' / 'xlintstds_64_sources').mkdir(parents=True)
    src = corpus / 'TESTING' / 'LIN' / 'chkxer.f'
    twin = build / 'TESTING' / 'LIN' / 'xlintstds_64_sources' / 'chkxer_64.f'
    for p in (src, twin):
        p.write_text('')

    dirs = assign_dirs([src, twin], [build, corpus])
    assert dirs[src.resolve()] == 'TESTING/LIN'
    assert dirs[twin.resolve()] == 'TESTING/LIN/xlintstds_64_sources'


def test_a_source_under_no_root_keeps_its_parent_name(tmp_path):
    """Nothing says where its tree begins, so the old answer is the only one."""
    outside = tmp_path / 'elsewhere' / 'deep' / 'x.f'
    outside.parent.mkdir(parents=True)
    outside.write_text('')
    root = tmp_path / 'src'
    root.mkdir()
    assert assign_dirs([outside], [root]) == {outside.resolve(): 'deep'}


def test_nested_roots_keep_the_most_specific_owner_in_either_order(tmp_path):
    broad = tmp_path / 'corpus'
    narrow = broad / 'generated'
    source = narrow / 'library' / 'unit.f90'
    for roots in ([broad, narrow], [narrow, broad]):
        assert assign_dirs([source], roots) == {source.resolve(): 'library'}


def test_stem_key_prefers_a_legacy_mapping_over_the_parent(tmp_path):
    source = tmp_path / 'library' / 'unit.f90'
    assert stem_key(source, {'unit': 'legacy/output'}) == 'legacy/output/unit.f90'
    assert stem_key(source, {}) == 'library/unit.f90'


def test_repo_root_recognizes_a_worktree_marker_and_an_export(tmp_path):
    worktree = tmp_path / 'worktree'
    (worktree / 'src' / 'nested').mkdir(parents=True)
    (worktree / '.git').write_text('gitdir: /some/repository/worktrees/worktree\n')
    assert find_repo_root(worktree / 'src' / 'nested') == worktree

    export = tmp_path / 'export'
    (export / '.github').mkdir(parents=True)
    assert find_repo_root(export) == export


def test_repo_root_is_absent_for_an_unmarked_tree(tmp_path, monkeypatch):
    ancestors = set(tmp_path.resolve().parents)
    exists = Path.exists
    is_dir = Path.is_dir

    # The test's temporary directory may itself live below a checkout.
    def exists_without_ancestor_git(path):
        return (path.name != '.git' or path.parent not in ancestors) and exists(path)

    def is_dir_without_ancestor_github(path):
        return (path.name != '.github' or path.parent not in ancestors) and is_dir(path)

    monkeypatch.setattr(Path, 'exists', exists_without_ancestor_git)
    monkeypatch.setattr(Path, 'is_dir', is_dir_without_ancestor_github)
    assert find_repo_root(tmp_path / 'unmarked') is None


def test_empty_compile_database_implies_no_roots(tmp_path):
    cc = tmp_path / 'compile_commands.json'
    cc.write_text('[]')
    assert roots_from_compile_commands(cc) == []


def test_build_only_compile_database_implies_only_the_build_root(tmp_path):
    build = tmp_path / 'build'
    source = build / 'generated' / 'unit.f90'
    cc = tmp_path / 'compile_commands.json'
    cc.write_text(json.dumps([
        {'directory': str(build), 'file': str(source), 'command': 'gfortran -c'},
    ]))
    assert roots_from_compile_commands(cc) == [build]


# ── where the roots come from: cc is a front-end, and only that ───────────

def test_roots_come_from_the_compile_database(tmp_path):
    """The database names BOTH trees: the build one and the corpus one.

    Nothing is declared.  The build tree is the entries' ``directory``; the
    corpus tree is the common prefix of the entries outside it.  A corpus
    root read off the database cannot drift from the build that produced it,
    which is the whole reason the database is the authority.

    The corpus here spans more than one directory below its root, which is
    what lets the common prefix be found at all and is the shape every real
    corpus has (LAPACK's files sit in seven directories under its root,
    MYSTRAN's in 35, NASTRAN-95's in three).  See
    ``test_a_single_directory_corpus_cannot_be_rooted`` for what a corpus
    that does not span one directory costs.
    """
    corpus = tmp_path / 'corpus'
    build = tmp_path / 'build'
    for d in (corpus / 'TESTING' / 'LIN', corpus / 'SRC',
              build / 'TESTING' / 'LIN' / 'g_64_sources'):
        d.mkdir(parents=True)
    src = corpus / 'TESTING' / 'LIN' / 'chkxer.f'
    lib = corpus / 'SRC' / 'saxpy.f'
    twin = build / 'TESTING' / 'LIN' / 'g_64_sources' / 'chkxer_64.f'
    for p in (src, lib, twin):
        p.write_text('')
    cc = tmp_path / 'compile_commands.json'
    cc.write_text(json.dumps([
        {'directory': str(build), 'file': str(src), 'command': 'gfortran -c'},
        {'directory': str(build), 'file': str(lib), 'command': 'gfortran -c'},
        {'directory': str(build), 'file': str(twin), 'command': 'gfortran -c'},
    ]))

    # Both roots, from the database alone.
    assert roots_from_compile_commands(cc) == [build, corpus]
    # ...and a config reaches the same answer through its PROTOCOL, which is
    # the corpus's one description now.  The commands are the same array; it
    # is wrapped because the config names a protocol and nothing else.
    proto = tmp_path / 'protocol.json'
    proto.write_text(json.dumps({
        'protocol_version': 1,
        'compilation': json.loads(cc.read_text()),
        'products': [],
    }))
    assert roots_from_config({'protocol': str(proto)}) == [build, corpus]

    # The point of having both: each file keeps its path below ITS OWN root,
    # so the corpus file and its generated mirror land in different trees'
    # directories instead of colliding.
    dirs = final_dirs([src, lib, twin], roots_from_compile_commands(cc))
    assert dirs[src] == 'TESTING/LIN'
    assert dirs[lib] == 'SRC'
    assert dirs[twin] == 'TESTING/LIN/g_64_sources'


def test_a_single_directory_corpus_cannot_be_rooted(tmp_path):
    """A documented limit of reading the corpus root off the database.

    The root is the common prefix of the corpus entries' directories, so a
    corpus whose files all sit in ONE directory answers with that directory:
    the file itself cannot say how far above it the tree begins.  Every
    corpus that needs a layout rule spans more than one directory (that is
    why it needs one), so this is recorded rather than worked around — an
    invented root would be a guess, and a guess is what the database is here
    to replace.
    """
    corpus = tmp_path / 'corpus'
    build = tmp_path / 'build'
    (corpus / 'src').mkdir(parents=True)
    build.mkdir()
    one = corpus / 'src' / 'only.f'
    one.write_text('')
    cc = tmp_path / 'compile_commands.json'
    cc.write_text(json.dumps([
        {'directory': str(build), 'file': str(one), 'command': 'gfortran -c'},
    ]))
    # The deepest directory that certainly contains it — not an invention.
    assert roots_from_compile_commands(cc) == [build, corpus / 'src']


def test_a_corpus_without_a_protocol_declares_no_roots():
    """No protocol means no answer — and a ``source_dirs`` scan is NOT one.

    A directory scan cannot say which trees a build spans (it cannot see the
    build tree at all), so it was never a substitute for the protocol.  It
    used to stand here as a fallback; the fallback is what let the converter
    and the builder disagree, so it is gone and this asserts its absence
    rather than its behaviour.
    """
    root = Path('/tmp/some/corpus')
    assert roots_from_config({'source_dirs': [str(root / 'mis'),
                                             str(root / 'mds')]}) is None


def test_no_config_means_no_declared_roots():
    assert roots_from_config(None) is None


# ── the contract, on trees of the corpora's own shape ─────────────────────

def test_every_lapack_key_resolves_to_a_real_file(tmp_path):
    """The regression: 3444 of 6794 keys named files that did not exist.

    A key that resolves nowhere is a file the builder cannot place — the
    overlay ended up holding neither the source nor its conversion, and the
    link failed on a symbol nothing defined.

    The tree is LAPACK's shape at its smallest.  It has to be a tree of that
    shape and not a hand-written expectation, because the defect was a
    *plausible* rule that happened to be wrong: ``src.parent.name`` is
    exactly right for a one-component tree.  LAPACK breaks it twice over —
    two directories whose last component differs but whose nesting does not
    (``TESTING/LIN`` against ``TESTING/EIG``), two whose last component is
    the SAME (``BLAS/SRC`` against ``SRC``, measured: 96 basenames live in
    two or more of them, 238 files), and a generated ``_64`` mirror that
    lives in the BUILD tree rather than in the corpus.
    """
    corpus = tmp_path / 'benchmarks' / 'lapack'
    build = tmp_path / 'build_lapack'
    sources = [
        _fortran(corpus / 'TESTING' / 'LIN' / 'chkxer.f'),
        _fortran(corpus / 'TESTING' / 'EIG' / 'chkxer.f'),
        _fortran(corpus / 'BLAS' / 'SRC' / 'saxpy.f'),
        _fortran(corpus / 'SRC' / 'saxpy.f'),
        _fortran(build / 'TESTING' / 'LIN' / 'xlintstds_64_sources'
                 / 'chkxer_64.f'),
    ]
    cc = tmp_path / 'compile_commands.json'
    cc.write_text(json.dumps([
        {'directory': str(build), 'file': str(s), 'command': 'gfortran -c'}
        for s in sources]))

    # Both trees, from the database alone: the build tree is the entries'
    # ``directory``, the corpus root the common prefix of the files outside
    # it.
    roots = roots_from_compile_commands(cc)
    assert roots == [build, corpus]

    dirs = final_dirs(sources, roots)
    keys = [stem_key(s, dirs) for s in sources]
    # One key per file.  The flat rule gave the two `saxpy.f` ONE answer
    # (both are `SRC`), which is the collision that lost 17 of 18 files
    # claiming a single path.
    assert len(set(keys)) == len(sources)
    # ...and every key names a file that is THERE, below the root that owns
    # it.  This is the assertion the 3444 failures were found by.
    missing = [k for k in keys
               if not any(os.path.isfile(os.path.join(r, k)) for r in roots)]
    assert missing == [], f'{len(missing)} keys resolve nowhere, e.g. {missing[:5]}'


def test_lapack_scans_every_participating_file(tmp_path):
    """The member set is the PROTOCOL's, not a hand-written directory list.

    The protocol is the only description a corpus has now, so what it names
    and what the plan converts are the same set by construction — this pins
    that they stay so, including the generated ``_64`` mirrors the protocol
    records and a directory scan has never seen.

    The fixture is that two-channel shape: the corpus ships
    ``BLAS/SRC/saxpy.f``, and its build GENERATES the ``_64`` mirror of it a
    level below, in the build tree, spelled ``${TREE}`` — which is what
    makes the protocol replayable in a tree other than the one it was
    captured from.  No scan of the corpus can reach the mirror, so a member
    set that contains it cannot have come from a scan.
    """
    import pytest
    from scripts_v2.build_plan import resolve
    from alforce.compile_commands import parse_compile_commands
    pytest.importorskip("alcorpora.private_protocol")
    from alcorpora.private_protocol import TREE

    tree = tmp_path / 'origin_release'
    corpus = tmp_path / 'benchmarks' / 'lapack'
    generated = _fortran(tree / 'BLAS' / 'SRC' / 'blas_64_sources'
                         / 'saxpy_64.f')
    shipped = _fortran(corpus / 'BLAS' / 'SRC' / 'saxpy.f')
    test_driver = _fortran(corpus / 'TESTING' / 'LIN' / 'chkxer.f')

    proto = _protocol(tmp_path, [
        {'directory': str(tree),
         'file': f'{TREE}/BLAS/SRC/blas_64_sources/saxpy_64.f',
         'command': 'gfortran -c'},
        {'directory': str(tree), 'file': str(shipped), 'command': 'gfortran -c'},
        {'directory': str(tree), 'file': str(test_driver),
         'command': 'gfortran -c'},
    ])
    tree_root = Path(tree)
    in_proto = {c.file for c in parse_compile_commands(proto,
                                                       tree_root=tree_root)}

    plan = resolve({'protocol': str(proto), 'tree_root': str(tree)})
    assert set(plan['sources']) == in_proto
    # The mirror is a member, and it is nowhere under the corpus.
    assert generated in set(plan['sources'])
    assert not any(corpus.rglob('saxpy_64.f'))


def test_a_single_level_corpus_is_untouched(tmp_path):
    """NASTRAN-95's dirs are one component, so the new rule is the old one.

    The fixture is its shape: three source directories, each one level below
    the corpus root, compiled from a build tree that records a ``directory``
    per directory it compiles from — 1830 units over ``mis``, ``mds`` and
    ``bd``.  Every key here is what the last component would have said, so
    the rule change cost this corpus nothing; the same rule must therefore
    leave it exactly as it was.
    """
    from alforce.compile_commands import parse_compile_commands

    tree = tmp_path / 'origin_release'
    corpus = tmp_path / 'benchmarks' / 'NASTRAN-95' / 'source'
    proto = _protocol(tmp_path, [
        {'directory': str(tree / sub),
         'file': str(_fortran(corpus / sub / f'{sub}1.f')),
         'command': 'gfortran -c'}
        for sub in ('mis', 'mds', 'bd')])

    srcs = sorted({c.file for c in parse_compile_commands(proto)})
    dirs = final_dirs(srcs, roots_from_compile_commands(proto))
    old = {f'{s.parent.name}/{s.name}' for s in srcs}
    assert {stem_key(s, dirs) for s in srcs} == old


def test_mystran_keys_are_root_relative_not_last_component(tmp_path):
    """MYSTRAN nests; the old rule dropped every component but the last.

    Its keys were wrong-but-self-consistent (no two of its sources share a
    basename, so nothing collided and the build looked in the same wrong
    place the pipeline wrote), which is why it went unnoticed.

    The prefix is asserted CONCRETELY, because a ``any('EMG/EMG1/' in k)``
    check cannot tell the right root from a wrong one: the substring is
    present whether the key is ``EMG/EMG1/x.f90`` (rooted at the corpus
    checkout) or ``Source/EMG/EMG1/x.f90`` (rooted at the tree the protocol
    actually names).  Measured on the corpus: the root is the CAPTURE tree's
    ``src_overlay``, so the key carries ``src_overlay``'s own leading
    components — ``Source/EMG/EMG1`` — and NOT ``src_overlay/`` itself,
    which is the root and never a component of the relative path.

    The fixture is that layering: a build tree one level DOWN
    (``origin_release/_build``, the entries' ``directory``) and the sources
    under ``origin_release/src_overlay`` — beside the vendored submodules
    the protocol also records, which is what makes the common prefix
    ``src_overlay`` rather than ``src_overlay/Source``.

    A wrong root is the expensive mistake here.  This corpus's protocol is
    the layered shape (an overlay directory between the tree root and the
    sources), and a mapping that roots at the build tree places all 3106
    units one to three levels too high — see
    ``test_a_converted_source_lands_where_the_build_looks``.
    """

    tree = tmp_path / 'build_mystran' / 'origin_release'
    overlay = tree / 'src_overlay'
    (tree / '_build').mkdir(parents=True)
    srcs = sorted({
        _fortran(overlay / 'Source' / 'EMG' / 'EMG1' / 'ELMDAT1.f90'),
        _fortran(overlay / 'Source' / 'ARPACK' / 'ARPACK_INFO_MSG.f90'),
        _fortran(overlay / 'submodules' / 'superlu' / 'SRC' / 'slamch.f'),
    })
    proto = _protocol(tmp_path, [
        {'directory': str(tree / '_build'), 'file': str(s),
         'command': 'gfortran -c'} for s in srcs])

    roots = roots_from_compile_commands(proto)
    assert roots == [tree / '_build', overlay]

    dirs = final_dirs(srcs, roots)
    keys = {stem_key(s, dirs) for s in srcs}
    assert 'Source/EMG/EMG1/ELMDAT1.f90' in keys, (
        'the key is not rooted where the protocol says the tree begins; '
        f'keys look like {sorted(k for k in keys if "EMG1" in k)[:3]}')
    assert not any(k.startswith('src_overlay/') for k in keys), (
        'the RELATIVE key must not repeat the root it was measured from; '
        f'e.g. {sorted(k for k in keys if k.startswith("src_overlay/"))[:2]}')
    assert not any(k.startswith('EMG1/') for k in keys), (
        'the rule fell back to the last component — the old, lossy '
        f'answer; e.g. {sorted(k for k in keys if k.startswith("EMG1/"))[:2]}')
    # Everything still has a key: the change renames, it does not drop.
    assert len(keys) == len(srcs)


# ── the decoupling contract: the config dies at the front end ─────────────

def test_nothing_downstream_parses_the_config_or_the_database():
    """Past the front end, code reads the PLAN — never the raw config.

    The failure this prevents is silent and remote: a consumer that rebuilds
    the file list or the layout from the raw config can disagree with the
    front end about it, and the disagreement shows up as a file placed where
    nobody looks.  The whole point of resolving once is that there is one
    answer.

    So: only the two front-end entry points may parse a compile database,
    scan a source tree, or build the source→dir map.  A new caller anywhere
    else fails here rather than in a build log months later.
    """
    import re
    from pathlib import Path as _P

    FRONT_END = {
        # resolves the plan (the only place a config becomes data)
        _P('scripts_v2/build_plan.py'),
        # the layout rule itself
        _P('src/alforce/output_layout.py'),
        # the database parser
        _P('src/alforce/compile_commands.py'),
        # the front-end assembly of the run's compiler facts: it reads the
        # database in order to fold it together with the caller's flags, so
        # it is part of resolving, not a downstream re-derivation of it
        _P('scripts_v2/compile_facts.py'),
        # the CLI's own argument handling (--compile-commands with no paths)
        _P('src/alforce/pipeline.py'),
        # the standalone driver's loader
        _P('.github/skills/convert/scripts/convert_project.py'),
    }
    # Names that re-derive what the front end already resolved.  Matched as
    # a bare substring, not with \b: the offending call is as likely to be
    # ``scan_sources_for_config(...)`` as ``scan_sources(...)``, and a word
    # boundary after ``scan_sources`` does not exist there (``_`` is a word
    # character), so a \b-anchored pattern misses the very call this guards.
    FORBIDDEN = ('parse_compile_commands', 'scan_sources', 'build_stem_map')

    offenders = []
    for base in ('src', 'scripts_v2'):
        for path in sorted((REPO / base).rglob('*.py')):
            rel = path.relative_to(REPO)
            if rel in FRONT_END or 'test' in path.name:
                continue
            text = path.read_text()
            for name in FORBIDDEN:
                if re.search(rf'{name}[A-Za-z_]*\s*\(', text):
                    offenders.append(f'{rel}: calls {name}...()')
    assert not offenders, (
        'the config/database must be resolved once, at the front end; these '
        'call sites re-derive it downstream:\n  ' + '\n  '.join(offenders))
