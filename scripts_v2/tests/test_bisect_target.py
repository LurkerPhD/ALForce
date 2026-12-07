"""Tests for find_bad_apples --target state filtering (edd/modules/bisect_mods.py).

The suspect set is selected from f2c_state.json stems whose state is in the
--target list (default PASS, preserving the historical behavior).
"""
import sys
import json
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.modules import bisect_mods as bm  # noqa: E402
from edd.mod import ABORT, NEXT  # noqa: E402
from edd import dependency  # noqa: E402
from edd.config import Tuning  # noqa: E402


def _ctx(tmp_path, monkeypatch, states=None, bfs=False,
         resume=False):
    from edd.modules import edd_mods  # noqa: F401

    class Args:
        def __init__(self):
            self.target = states
            self.bfs = bfs
            self.batches = 4
            self.resume = resume

    class Ctx:
        target_dir = tmp_path
        state_path = tmp_path / 'f2c_state.json'
        args = Args()
        # A resolved plan, as the front end produces (scripts_v2.build_plan): the
        # downstream reads the plan and never the raw config, so a fixture
        # that hands over only 'source_dirs' is not a config any code past
        # the front end accepts.  Tests that need sources assign them here.
        cfg = {'sources': [],
               'source_to_dir': {}, 'tree_roots': [tmp_path],
               'file_flags': {}}
        stem_status = {}
        cpp_candidates = tmp_path / 'cpp_candidates'
        fflags = []
        cxxflags = []

        def pass_wip_set(self):
            return {s for s, v in self.stem_status.items()
                    if v in ('PASS', 'WIP')}

    # No scan stub: the scan is the front end's job now, and the fixture's
    # cfg carries the resolved plan it produced.
    # A present candidates dir with output makes the prepare-time ensure a
    # no-op, keeping the target-filter tests focused on state filtering.
    cpp = tmp_path / 'cpp_candidates'
    cpp.mkdir(exist_ok=True)
    (cpp / '_pipeline_done').touch()
    (cpp / 'placeholder.cpp').write_text('int x;')
    ctx = Ctx()
    return ctx


def test_target_default_pass(tmp_path, monkeypatch):
    """Default (no --target) keeps historical behavior: suspect = all PASS."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO,
                         'c.f': st.STATE_DIFF, 'd.f': st.STATE_PASS}}))
    ctx = _ctx(tmp_path, monkeypatch)
    assert bm.bisect_prepare(ctx) == NEXT
    assert sorted(ctx.suspect) == ['a.f', 'd.f']


def test_target_todo(tmp_path, monkeypatch):
    """--target TODO selects only TODO stems."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO,
                         'c.f': st.STATE_DIFF, 'd.f': st.STATE_TODO}}))
    ctx = _ctx(tmp_path, monkeypatch, states=['TODO'])
    assert bm.bisect_prepare(ctx) == NEXT
    assert sorted(ctx.suspect) == ['b.f', 'd.f']


def test_target_build_fail_and_diff(tmp_path, monkeypatch):
    """Multiple states can be combined: BUILD_FAIL + DIFF."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_BUILD,
                         'c.f': st.STATE_DIFF, 'd.f': st.STATE_TIMEOUT}}))
    ctx = _ctx(tmp_path, monkeypatch, states=['BUILD_FAIL', 'DIFF'])
    assert bm.bisect_prepare(ctx) == NEXT
    assert sorted(ctx.suspect) == ['b.f', 'c.f']


def test_target_normalizes_case_and_alias(tmp_path, monkeypatch):
    """State names are case/underscore-insensitive; FAIL aliases BUILD_FAIL."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_BUILD,
                         'c.f': st.STATE_DIFF, 'd.f': st.STATE_TODO}}))
    ctx = _ctx(tmp_path, monkeypatch, states=['build_fail', 'diff'])
    assert bm.bisect_prepare(ctx) == NEXT
    assert sorted(ctx.suspect) == ['b.f', 'c.f']


def test_target_unknown_ignored(tmp_path, monkeypatch):
    """Unknown state names are dropped; empty result falls back to PASS."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO}}))
    ctx = _ctx(tmp_path, monkeypatch, states=['NOPE'])
    assert bm.bisect_prepare(ctx) == NEXT
    assert sorted(ctx.suspect) == ['a.f']


# ── --resume × --target conflict ──────────────────────────────
def test_resume_with_nondefault_target_aborts(tmp_path, monkeypatch):
    """--resume restores suspect from the checkpoint; a non-default --target
    would be silently ignored, so it must be rejected explicitly."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO}}))
    (tmp_path / 'progress_ckpt.json').write_text(json.dumps(
        {'clean': ['a.f'], 'suspect': ['b.f'], 'bad': [],
         'log_seq': 3, 'pending': []}))
    ctx = _ctx(tmp_path, monkeypatch, states=['TODO'], resume=True)
    assert bm.bisect_prepare(ctx) == ABORT


def test_resume_with_default_target_ok(tmp_path, monkeypatch):
    """--resume with default --target (PASS) is not a conflict: it matches
    what the checkpoint was bisecting."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO}}))
    (tmp_path / 'progress_ckpt.json').write_text(json.dumps(
        {'clean': ['a.f'], 'suspect': ['b.f'], 'bad': [],
         'log_seq': 3, 'pending': []}))
    ctx = _ctx(tmp_path, monkeypatch, states=['PASS'], resume=True)
    assert bm.bisect_prepare(ctx) == NEXT
    assert ctx.suspect == ['b.f']


def test_resume_no_checkpoint_with_target_ok(tmp_path, monkeypatch):
    """--resume with a non-default --target and NO checkpoint is fine: there
    is nothing to resume, so the normal target filter applies."""
    from edd import state as st
    import json
    (tmp_path / 'f2c_state.json').write_text(json.dumps(
        {'stem_status': {'a.f': st.STATE_PASS, 'b.f': st.STATE_TODO}}))
    ctx = _ctx(tmp_path, monkeypatch, states=['TODO'], resume=True)
    assert bm.bisect_prepare(ctx) == NEXT
    assert sorted(ctx.suspect) == ['b.f']


def test_bisect_layer_start_defers_blocked_producer(tmp_path):
    """A producer stays suspect until every consumer is clean."""
    cpp = tmp_path / 'cpp_candidates'
    work = cpp / '.f2c_work'
    work.mkdir(parents=True)
    (work / 'parse.json').write_text(json.dumps({'files': [
        {'source_path': str(tmp_path / 'consumer' / 'a.f'),
         'units': [{'__type__': 'Subroutine', 'name': 's', 'body': [
             {'__type__': 'UseStmt', 'module_name': 'B'}]}]},
        {'source_path': str(tmp_path / 'producer' / 'b.f90'),
         'units': [{'__type__': 'Module', 'name': 'B', 'body': []}]},
    ]}))
    status = {'consumer/a.f': 'TODO', 'producer/b.f90': 'TODO'}
    deps = dependency.build_index(cpp, status, [], {})

    class Args:
        batches = 2

    class Ctx:
        pass

    ctx = Ctx()
    ctx.target_dir = tmp_path
    ctx.deps = deps
    ctx.stem_status = dict(status)
    ctx.clean = set()
    ctx.suspect = ['consumer/a.f', 'producer/b.f90']
    ctx.batch_queue = []
    ctx.layer_queue = [(0, ['consumer/a.f']), (1, ['producer/b.f90'])]
    ctx.args = Args()
    assert bm.bisect_layer_start(ctx) == NEXT
    assert ctx.batch_queue == [(['consumer/a.f'], 1, None)]

    ctx.batch_queue = []
    assert bm.bisect_layer_start(ctx) == NEXT
    assert ctx.batch_queue == []
    assert 'producer/b.f90' in ctx.suspect


def test_prepare_converts_before_index_when_candidates_missing(tmp_path,
                                                               monkeypatch):
    """A fresh target (no cpp_candidates) must convert before the MODULE/USE
    index is built — the index is read from the pipeline parse.json, which
    only exists after conversion.  Regression: a from-scratch --all-cpp run
    built the index against a missing cpp_candidates, so every stem landed
    in one flat layer (0 producers, 0 edges)."""
    import json
    import shutil
    from edd.modules import edd_mods

    consumer = tmp_path / 'consumer' / 'a.f'
    producer = tmp_path / 'producer' / 'b.f90'
    parse_files = [
        {'source_path': str(consumer), 'units': [
            {'__type__': 'Subroutine', 'name': 's', 'body': [
                {'__type__': 'UseStmt', 'module_name': 'B'}]}]},
        {'source_path': str(producer), 'units': [
            {'__type__': 'Module', 'name': 'B', 'body': []}]},
    ]

    def fake_f2c_run(ctx, **kw):
        work = ctx.cpp_candidates / '.f2c_work'
        work.mkdir(parents=True, exist_ok=True)
        (work / 'parse.json').write_text(json.dumps({'files': parse_files}))
        (ctx.cpp_candidates / '_pipeline_done').touch()
        (ctx.cpp_candidates / 'producer' / 'b.cpp').parent.mkdir(
            parents=True, exist_ok=True)
        (ctx.cpp_candidates / 'producer' / 'b.cpp').write_text('int b;')
        ctx.state_path.write_text(json.dumps({
            'stem_status': {'consumer/a.f': 'TODO',
                            'producer/b.f90': 'TODO'},
            'updated': 'x'}))

    monkeypatch.setattr(edd_mods.f2c_mod, 'run', fake_f2c_run)
    ctx = _ctx(tmp_path, monkeypatch)
    # _ctx pre-creates candidates; delete them to simulate a fresh target.
    shutil.rmtree(ctx.cpp_candidates)
    ctx.args.all_cpp = True

    assert bm.bisect_prepare(ctx) == NEXT
    assert ctx.deps.module_defs == {'producer/b.f90': {'b'}}
    assert ctx.layer_queue == [(0, ['consumer/a.f']),
                               (1, ['producer/b.f90'])]


def test_build_layer_queue_sorts_by_line_count_ascending():
    """Within each dependency layer, stems are ordered by source line count
    ascending — the smallest files are bisected first."""
    class Deps:
        def conversion_layers(self):
            return {}, [['b.f90', 'a.f'], ['d.f90', 'c.f90']]

    class Ctx:
        deps = Deps()
        suspect = ['a.f', 'b.f90', 'c.f90', 'd.f90']
        stem_status = {'a.f': 'TODO', 'b.f90': 'TODO',
                       'c.f90': 'TODO', 'd.f90': 'TODO'}
        stem_line_counts = {'a.f': 300, 'b.f90': 10,
                            'c.f90': 50, 'd.f90': 500}

    queue = bm._build_layer_queue(Ctx())
    assert queue == [(0, ['b.f90', 'a.f']), (1, ['c.f90', 'd.f90'])]


def test_prepare_records_line_counts_and_orders_layer(tmp_path, monkeypatch):
    """bisect_prepare records each stem's source line count and orders each
    dependency layer smallest-first (regression: without the counts the
    layer queue keeps the scan order and large stems are bisected first)."""
    import json
    from edd.modules import edd_mods

    consumer_a = tmp_path / 'consumer' / 'a.f'
    consumer_c = tmp_path / 'consumer' / 'c.f'
    producer_b = tmp_path / 'producer' / 'b.f90'
    for p in (consumer_a, consumer_c, producer_b):
        p.parent.mkdir(parents=True, exist_ok=True)
    consumer_a.write_text('a\n' * 300)
    consumer_c.write_text('c\n' * 5)
    producer_b.write_text('b\n' * 10)

    parse_files = [
        {'source_path': str(consumer_a), 'units': [
            {'__type__': 'Subroutine', 'name': 's', 'body': [
                {'__type__': 'UseStmt', 'module_name': 'B'}]}]},
        {'source_path': str(consumer_c), 'units': [
            {'__type__': 'Subroutine', 'name': 't', 'body': [
                {'__type__': 'UseStmt', 'module_name': 'B'}]}]},
        {'source_path': str(producer_b), 'units': [
            {'__type__': 'Module', 'name': 'B', 'body': []}]},
    ]

    def fake_f2c_run(ctx, **kw):
        work = ctx.cpp_candidates / '.f2c_work'
        work.mkdir(parents=True, exist_ok=True)
        (work / 'parse.json').write_text(json.dumps({'files': parse_files}))
        (ctx.cpp_candidates / '_pipeline_done').touch()
        ctx.state_path.write_text(json.dumps({
            'stem_status': {'consumer/a.f': 'TODO',
                            'consumer/c.f': 'TODO',
                            'producer/b.f90': 'TODO'},
            'updated': 'x'}))

    monkeypatch.setattr(edd_mods.f2c_mod, 'run', fake_f2c_run)

    class Args:
        all_cpp = True
        resume = False

    class Ctx:
        target_dir = tmp_path
        state_path = tmp_path / 'f2c_state.json'
        cpp_candidates = tmp_path / 'cpp_candidates'
        args = Args()
        # A resolved plan, as the front end produces (scripts_v2.build_plan): the
        # downstream reads the plan and never the raw config, so a fixture
        # that hands over only 'source_dirs' is not a config any code past
        # the front end accepts.  Tests that need sources assign them here.
        cfg = {'sources': [],
               'source_to_dir': {}, 'tree_roots': [tmp_path],
               'file_flags': {}}
        stem_status = {}
        fflags = []
        cxxflags = []

        def pass_wip_set(self):
            return set()

    ctx = Ctx()
    # The three sources this test counts arrive the way they do in a real
    # run: in the plan the front end resolved, not by a re-scan here.
    ctx.cfg['sources'] = [consumer_a, consumer_c, producer_b]
    ctx.cfg['source_to_dir'] = {consumer_a: 'consumer', consumer_c: 'consumer',
                                producer_b: 'producer'}
    assert bm.bisect_prepare(ctx) == NEXT
    assert ctx.stem_line_counts == {'consumer/a.f': 300,
                                    'consumer/c.f': 5,
                                    'producer/b.f90': 10}
    assert ctx.layer_queue == [(0, ['consumer/c.f', 'consumer/a.f']),
                               (1, ['producer/b.f90'])]


def test_bisect_single_bad_fix_done_requeues(tmp_path, monkeypatch):
    """With --fix, an isolated bad apple runs the EDD fix flow and is
    re-queued for immediate re-verification instead of being reported as
    bad (the fixed stem goes to the FRONT of the build queue, not the back
    of the dependency-ordered layer queue)."""
    status = {'mis/a.f': 'TODO'}
    deps = dependency.ModuleDependencies(order=list(status))

    class Args:
        fix = True
        batches = 2

    class Ctx:
        pass

    ctx = Ctx()
    ctx.target_dir = tmp_path
    ctx.batch = ['mis/a.f']
    ctx.batch_level = 3
    ctx.build_ok = False
    ctx.output = 'build failed'
    ctx.fail_details = ''
    ctx.suspect = ['mis/a.f']
    ctx.clean = set()
    ctx.bad = set()
    ctx.stem_status = dict(status)
    ctx.deps = deps
    ctx.args = Args()
    ctx.tuning = Tuning()  # default: BUILD_FAIL/CRASHED/DIFF/SLOW/TIMEOUT
    ctx.log_path = tmp_path / 'bad.log'
    ctx.batch_queue = []

    monkeypatch.setattr(bm, '_fix_bad_stem', lambda c, k: 'done')
    assert bm.bisect_batch_classify(ctx) == NEXT
    assert 'mis/a.f' in ctx.suspect
    assert 'mis/a.f' not in ctx.bad
    # pop() takes from the end, so the appended singleton is the next build.
    assert ctx.batch_queue == [(['mis/a.f'], 3, None)]


# ── origin/baseline requirement ───────────────────────────────
def test_bisect_ensure_origin_ok(tmp_path, monkeypatch):
    """find_bad_apples must have a benchmark baseline; origin present → NEXT."""
    class Args:
        mode = 'debug'

    class Ctx:
        args = Args()
        origin_dir = tmp_path / 'origin'

    called = {}
    monkeypatch.setattr(bm, 'bench', type('FakeBench', (), {
        'ensure_origin': lambda self, ctx, **kw: called.setdefault(
            'args', (kw['mode'], kw['timeout'])) or True})())

    ctx = Ctx()
    assert bm.bisect_ensure_origin(ctx) == NEXT
    assert called['args'] == ('debug', 1800)


def test_bisect_ensure_origin_aborts_when_missing(tmp_path, monkeypatch):
    """No baseline → abort (benchmark would misjudge every batch a failure)."""
    class Args:
        mode = 'debug'

    class Ctx:
        args = Args()
        origin_dir = tmp_path / 'origin'

    monkeypatch.setattr(bm, 'bench', type('FakeBench', (), {
        'ensure_origin': lambda self, ctx, mode, timeout: False})())

    ctx = Ctx()
    assert bm.bisect_ensure_origin(ctx) == ABORT


def test_bisect_flow_starts_with_git_check():
    flow = bm.bisect_flow(None)
    assert flow[0] == 'edd_git_critical'
    assert 'bisect_ensure_origin' in flow
    assert 'bisect_prepare' in flow


def test_bisect_git_critical_aborts_on_dirty(tmp_path, monkeypatch):
    """With ``--fix`` a dirty critical path (src/, tests/) aborts the flow —
    the run is about to commit to them, so it must start clean."""
    from edd.modules import edd_mods
    monkeypatch.setattr(
        edd_mods, 'check_critical_clean',
        lambda *a, **k: ['src/alforce/runtime/write.h'])
    monkeypatch.setattr(edd_mods, 'git_status_all',
                        lambda *a, **k: {'all': ['src/alforce/runtime/write.h'],
                                      'untracked': [], 'deleted': [],
                                      'staged': []})

    class _FixCtx:
        fix = True

    assert bm.bisect_flow(None)[0] == 'edd_git_critical'
    assert edd_mods.edd_git_critical(_FixCtx()) == ABORT


def test_without_fix_a_dirty_critical_path_is_only_a_warning(monkeypatch):
    """Without ``--fix`` the run only READS: it converts, builds and compares,
    and commits nothing.  Refusing to start made a verification run
    impossible without committing work-in-progress first."""
    from edd.modules import edd_mods
    monkeypatch.setattr(
        edd_mods, 'check_critical_clean',
        lambda *a, **k: ['src/alforce/runtime/write.h'])
    monkeypatch.setattr(edd_mods, 'git_status_all',
                        lambda *a, **k: {'all': ['src/alforce/runtime/write.h'],
                                      'untracked': [], 'deleted': [],
                                      'staged': []})

    class _ReadOnlyCtx:
        fix = False

    assert edd_mods.edd_git_critical(_ReadOnlyCtx()) == NEXT


# ── baseline: clean set as one version before N-way split (resume only) ──
class _BlCtx:
    def __init__(self, clean, tmp_path=None):
        self.clean = set(clean)
        self.stem_status = {k: 'PASS' for k in clean}
        self.stem_status.update({f'x{i}.f': 'TODO' for i in range(3)})
        # bisect_baseline now archives the build+bench output to
        # bisect_logs and stamps its summary line with the log name —
        # mirror the real EddContext fields the batch path uses.
        self.bisect_log_seq = 0
        self.bisect_log_dir = (tmp_path / 'bisect_logs') if tmp_path else None
        self.log_path = None
        self.cur_seq = None


def test_bisect_baseline_pass(tmp_path, monkeypatch):
    """A green clean-set baseline → NEXT (proceed to bisect)."""
    ctx = _BlCtx(['a.f', 'b.f'], tmp_path)
    monkeypatch.setattr(
        bm.build, 'build_and_bench',
        lambda ctx, **kw: (True, 'PASS: 130', '', 1.0))
    assert bm.bisect_baseline(ctx) == NEXT
    # status restored (clean back to PASS)
    assert ctx.stem_status['a.f'] == 'PASS'


def test_bisect_baseline_fail_aborts(tmp_path, monkeypatch):
    """A failing clean-set baseline (DIFF/CRASH) → ABORT: bisecting on a
    broken foundation would misjudge every batch."""
    ctx = _BlCtx(['a.f', 'b.f'], tmp_path)
    monkeypatch.setattr(
        bm.build, 'build_and_bench',
        lambda ctx, **kw: (True, 'FAIL some_test', 'FAIL some_test', 1.0))
    assert bm.bisect_baseline(ctx) == ABORT


def test_bisect_baseline_build_fail_aborts(tmp_path, monkeypatch):
    """Clean set fails to build → ABORT."""
    ctx = _BlCtx(['a.f', 'b.f'], tmp_path)
    monkeypatch.setattr(
        bm.build, 'build_and_bench',
        lambda ctx, **kw: (False, 'build error', '', 0.0))
    assert bm.bisect_baseline(ctx) == ABORT


def test_bisect_flow_resume_runs_baseline():
    """Resume flow includes the baseline step after prepare."""
    class Args:
        resume = True
    flow = bm.bisect_flow(type('C', (), {'args': Args()})())
    branch = next(i for i in flow if isinstance(i, dict) and 'branch' in i)
    assert branch['branch'] == 'baseline'
    assert branch['cases']['resume'] == ['bisect_baseline']
    assert branch['cases']['fresh'] == []


def test_bisect_flow_fresh_skips_baseline():
    """Fresh (non-resume) flow never runs the baseline step."""
    class Args:
        resume = False
    flow = bm.bisect_flow(type('C', (), {'args': Args()})())
    branch = next(i for i in flow if isinstance(i, dict) and 'branch' in i)
    assert branch['cases']['fresh'] == []  # baseline omitted entirely


def test_fresh_start_purges_previous_checkpoint_files(tmp_path, monkeypatch):
    """A fresh (non-resume) bisect_prepare must delete the previous run's
    progress_ckpt.json.

    --resume restores from progress_ckpt.json, so the file is load-bearing
    for resume; but a fresh --all-cpp start must not inherit the prior run's
    settled sets / cur_converted (a leftover cur_converted misjudged an
    innocent stem CHK_OGEL_ZEROS_USE_IFs as a bad apple).  This pins the
    fresh-start purge so the next run begins from a clean slate.  The
    events/graph/html files are regenerated by _publish_web on the same
    path, so only the checkpoint is purged.
    """
    ctx = _ctx(tmp_path, monkeypatch)
    (tmp_path / bm.CKPT_NAME).write_text('stale')
    assert (tmp_path / bm.CKPT_NAME).exists()
    assert bm.bisect_prepare(ctx) == NEXT
    assert not (tmp_path / bm.CKPT_NAME).exists(), \
        "fresh start should purge progress_ckpt.json"


# ── retiring a bad apple must not touch its namesakes ────────────────────

def _retire_ctx(tmp_path):
    """A ctx good enough for _fallback_to_fortran (it only needs paths)."""
    class Ctx:
        cpp_candidates = tmp_path / 'cpp_candidates'
        build_curr = tmp_path / 'build_curr'
    return Ctx()


def test_retiring_a_bad_apple_leaves_same_named_files_alone(tmp_path):
    """A bare-stem rglob deleted every namesake, not just the retired stem.

    LAPACK has 18 ``chkxer_64`` (one per ``x*_64_sources`` group) and two
    ``chkxer``.  Retiring one destroyed all of them; their own targets then
    had no artifact and the link failed on ``undefined reference to
    `chkxer_64_'`` — an error naming no file, which the bisect could only
    read as a global build failure.
    """
    ctx = _retire_ctx(tmp_path)
    for group in ('xlintstds', 'xlintstc', 'xeigtstz'):
        d = ctx.cpp_candidates / 'TESTING/LIN' / f'{group}_64_sources'
        d.mkdir(parents=True)
        (d / 'chkxer_64.cpp').write_text('')
        (d / 'chkxer_64.h').write_text('')
    victim = 'TESTING/LIN/xlintstds_64_sources/chkxer_64.f'

    bm._fallback_to_fortran(ctx, victim)

    assert not (ctx.cpp_candidates / 'TESTING/LIN/xlintstds_64_sources'
                / 'chkxer_64.cpp').exists(), 'the retired stem kept its .cpp'
    for group in ('xlintstc', 'xeigtstz'):
        namesake = (ctx.cpp_candidates / 'TESTING/LIN'
                    / f'{group}_64_sources' / 'chkxer_64.cpp')
        assert namesake.exists(), f'retiring one stem also retired {group}'


def test_retiring_a_corpus_stem_keeps_its_mirror(tmp_path):
    """The corpus file and its generated twin are different stems."""
    ctx = _retire_ctx(tmp_path)
    corpus = ctx.cpp_candidates / 'TESTING/LIN'
    corpus.mkdir(parents=True)
    (corpus / 'chkxer.cpp').write_text('')
    eig = ctx.cpp_candidates / 'TESTING/EIG'
    eig.mkdir(parents=True)
    (eig / 'chkxer.cpp').write_text('')

    bm._fallback_to_fortran(ctx, 'TESTING/LIN/chkxer.f')

    assert not (corpus / 'chkxer.cpp').exists()
    assert (eig / 'chkxer.cpp').exists(), 'the namesake in another dir went too'


def test_retiring_also_clears_the_matching_object(tmp_path):
    """The stale .cpp.o would otherwise be reused by the next build."""
    ctx = _retire_ctx(tmp_path)
    src = ctx.cpp_candidates / 'TESTING/LIN'
    src.mkdir(parents=True)
    (src / 'chkxer.cpp').write_text('')
    obj_dir = ctx.build_curr / '_build' / 'TESTING/LIN/CMakeFiles/x.dir'
    obj_dir.mkdir(parents=True)
    (obj_dir / 'chkxer.cpp.o').write_text('')
    other = ctx.build_curr / '_build' / 'TESTING/EIG/CMakeFiles/y.dir'
    other.mkdir(parents=True)
    (other / 'chkxer.cpp.o').write_text('')

    bm._fallback_to_fortran(ctx, 'TESTING/LIN/chkxer.f')

    assert not (obj_dir / 'chkxer.cpp.o').exists()
    assert (other / 'chkxer.cpp.o').exists(), "another dir's object was removed"
