"""`_find_src_file` reads the PLAN, not a config field the plan replaced.

The EDD fix flow hands the agent a prompt with `{src_file}` in it — the source
the failure is about.  It was found by walking `cfg['source_dirs']`, which is
exactly the field a corpus with a compile database must NOT keep: the plan's
sources come from the database (``build_plan.resolve``), and the database also
names the BUILD tree, where LAPACK's generated `_64` mirrors live.  A
hand-declared `source_dirs` lists neither the mirrors nor anything else the
database knows.

So a config that drops `source_dirs` — the right shape once a compile database
is the authority — would silently give the agent an EMPTY src_file.  Reading
the plan instead finds every source in the corpus, mirrors included.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import fix  # noqa: E402


def _cfg(tmp_path):
    """A resolved plan shaped like one a compile database produces.

    Two trees, because that is what a database implies: the corpus and the
    build tree that holds generated sources.  `source_dirs` is deliberately
    ABSENT — that is the config shape this test exists to support.
    """
    corpus = tmp_path / 'corpus'
    build = tmp_path / 'build'
    (corpus / 'SRC').mkdir(parents=True)
    (build / 'SRC' / 'lapack_64_sources').mkdir(parents=True)
    a = corpus / 'SRC' / 'isamax.f'
    a.write_text('      REAL FUNCTION ISAMAX()\n      END\n')
    b = build / 'SRC' / 'lapack_64_sources' / 'isamax_64.f'
    b.write_text('      REAL FUNCTION ISAMAX_64()\n      END\n')
    return {
        'sources': [a, b],
        'tree_roots': [corpus, build],
        'source_to_dir': {a: 'SRC', b: 'SRC/lapack_64_sources'},
    }


def test_a_corpus_source_is_found_from_the_plan(tmp_path):
    cfg = _cfg(tmp_path)
    got = fix._find_src_file(cfg, 'SRC/isamax.f')
    assert got and Path(got).name == 'isamax.f', got


def test_a_build_tree_mirror_is_found(tmp_path):
    """The `_64` mirror lives in the build tree; `source_dirs` never named it."""
    cfg = _cfg(tmp_path)
    got = fix._find_src_file(cfg, 'SRC/lapack_64_sources/isamax_64.f')
    assert got and Path(got).name == 'isamax_64.f', (
        f'a generated mirror must be findable from the plan, got {got!r}')


def test_no_source_dirs_still_works(tmp_path):
    """The point: the config no longer carries source_dirs at all."""
    cfg = _cfg(tmp_path)
    assert 'source_dirs' not in cfg
    assert fix._find_src_file(cfg, 'SRC/isamax.f')


def test_an_unknown_stem_is_empty_not_an_error(tmp_path):
    """A miss stays a miss — the prompt gets an empty field, not a traceback."""
    cfg = _cfg(tmp_path)
    assert fix._find_src_file(cfg, 'SRC/nope.f') == ''
