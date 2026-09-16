"""edd_loop publishes the same progress page find_bad_apples does.

The page itself is shared (``edd.webprogress``); what these tests pin is that
the EDD flow actually DRIVES it — writes the graph/events/page at start, and
appends one event per stem it lands.  Without that the shared page machinery
is dead code as far as edd_loop is concerned.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import config  # noqa: E402
from edd import state as st  # noqa: E402
from edd import webprogress  # noqa: E402
from edd.context import EddContext  # noqa: E402
from edd.modules import edd_mods  # noqa: E402
from edd.mod import NEXT  # noqa: E402

from dummy_project import generate_dummy_project  # noqa: E402


class _Args:
    """Minimal argparse stand-in (same shape the other edd tests use)."""

    def __init__(self):
        self.resume = True
        self.reset = False
        self.retry = False
        self.all_cpp = False
        self.keep_going = True
        self.fix = False
        self.advance = None
        self.mode = 'release'
        self.strategy = 'overwrite'
        self.jobs = 1
        self.incremental = False
        self.fresh = False
        self.agent = 'claude'
        self.target = ['PASS']
        self.batches = 4


@pytest.fixture(autouse=True)
def _clean_git(monkeypatch):
    """The flow starts with a git critical-path check; keep it off the repo."""
    monkeypatch.setattr(edd_mods, 'check_critical_clean', lambda paths: True)
    monkeypatch.setattr(edd_mods, 'git_status_all', lambda: [])


def _publish_fixture(tmp_path):
    """A dummy project with its dependency index built, ready to publish."""
    root = tmp_path / 'dummy'
    generate_dummy_project(root, n_files=20)
    ctx = EddContext(config.load_config(root / 'dummy.json'), _Args())
    ctx.stem_status = {
        'Source/f000.f90': st.STATE_PASS,
        'Source/f001.f90': st.STATE_TODO,
        'Source/f002.f90': st.STATE_F2C_FAIL,
    }
    edd_mods.build_dependency_index(ctx)
    return root, ctx


class TestPublish:
    def test_publish_writes_graph_events_and_page(self, tmp_path):
        root, ctx = _publish_fixture(tmp_path)
        edd_mods._progress_publish(ctx)

        for name in (webprogress.GRAPH_NAME, webprogress.EVENTS_NAME,
                     webprogress.HTML_NAME):
            assert (root / name).exists(), f'{name} was not published'

    def test_graph_carries_the_dependency_layers(self, tmp_path):
        root, ctx = _publish_fixture(tmp_path)
        edd_mods._progress_publish(ctx)

        graph = json.loads((root / webprogress.GRAPH_NAME).read_text())
        assert graph['total'] == len(ctx.stem_status)
        assert graph['layers'], 'the page draws its layer grid from this'

    def test_init_event_states_the_scope_with_edd_states(self, tmp_path):
        """The EDD loop has no clean/bad/suspect sets — it must translate its
        own states into the page's three buckets, or the grid greys out."""
        root, ctx = _publish_fixture(tmp_path)
        edd_mods._progress_publish(ctx)

        events = [json.loads(ln)
                  for ln in (root / webprogress.EVENTS_NAME).read_text().split('\n')
                  if ln.strip()]
        init = next(e for e in events if e['type'] == 'init')
        assert init['clean'] == ['Source/f000.f90']
        assert init['bad'] == ['Source/f002.f90']
        assert init['suspect'] == ['Source/f001.f90']

    def test_publish_snapshots_the_baseline_checkpoint(self, tmp_path):
        """The page's counters read the CHECKPOINT, not the init event.

        The checkpoint is otherwise written per landed stem, so a run that
        starts with every stem already PASS lands none, the file never
        exists, and the page paints every stem "pending" with the header
        reading clean 0 on a run that is finished and green.
        """
        root, ctx = _publish_fixture(tmp_path)
        for key in list(ctx.stem_status):
            ctx.stem_status[key] = st.STATE_PASS
        edd_mods._progress_publish(ctx)

        ckpt_path = root / webprogress.CKPT_NAME
        assert ckpt_path.exists(), (
            'the baseline state must be snapshotted at publish time; the '
            'per-stem checkpoint never fires when no stem lands')
        ckpt = json.loads(ckpt_path.read_text())
        assert len(ckpt['clean']) == len(ctx.stem_status)
        assert ckpt['suspect'] == []
        assert ckpt['bad'] == []

    def test_publish_checkpoint_matches_the_mixed_baseline(self, tmp_path):
        """A partial baseline is snapshotted truthfully, not as all-or-nothing."""
        root, ctx = _publish_fixture(tmp_path)
        edd_mods._progress_publish(ctx)

        ckpt = json.loads((root / webprogress.CKPT_NAME).read_text())
        assert ckpt['clean'] == ['Source/f000.f90']
        assert ckpt['bad'] == ['Source/f002.f90']
        assert ckpt['suspect'] == ['Source/f001.f90']


class TestStemEvents:
    def test_landing_a_stem_appends_one_batch_event(self, tmp_path):
        root, ctx = _publish_fixture(tmp_path)
        edd_mods._progress_publish(ctx)
        before = len((root / webprogress.EVENTS_NAME).read_text().splitlines())

        ctx.key = 'Source/f001.f90'
        ctx.stem_status[ctx.key] = st.STATE_PASS
        edd_mods._progress_stem(ctx)

        lines = [ln for ln in (root / webprogress.EVENTS_NAME).read_text().split('\n')
                 if ln.strip()]
        assert len(lines) == before + 1

    def test_publish_is_not_called_per_stem(self, tmp_path):
        """Publishing truncates the stream — a per-stem publish would erase
        the history the page reads, leaving exactly one event."""
        root, ctx = _publish_fixture(tmp_path)
        edd_mods._progress_publish(ctx)
        for _ in range(3):
            ctx.key = 'Source/f001.f90'
            ctx.stem_status[ctx.key] = st.STATE_PASS
            edd_mods._progress_stem(ctx)

        lines = [ln for ln in (root / webprogress.EVENTS_NAME).read_text().split('\n')
                 if ln.strip()]
        assert len(lines) == 4, (
            'init + 3 stem events expected; the stream was truncated')

    def test_event_seq_is_unique(self, tmp_path):
        """The page keys its tree by seq — a duplicate collapses two nodes
        into one and silently loses the earlier."""
        root, ctx = _publish_fixture(tmp_path)
        edd_mods._progress_publish(ctx)
        for key in ('Source/f001.f90', 'Source/f002.f90'):
            ctx.key = key
            edd_mods._progress_stem(ctx)

        batches = [json.loads(ln)
                   for ln in (root / webprogress.EVENTS_NAME).read_text().split('\n')
                   if ln.strip()]
        seqs = [b['seq'] for b in batches if b['type'] == 'batch']
        assert len(seqs) == len(set(seqs)), f'duplicate seq in {seqs}'

    def test_ckpt_reflects_the_latest_status(self, tmp_path):
        root, ctx = _publish_fixture(tmp_path)
        edd_mods._progress_publish(ctx)
        ctx.key = 'Source/f001.f90'
        ctx.stem_status[ctx.key] = st.STATE_PASS
        edd_mods._progress_stem(ctx)

        ckpt = json.loads((root / webprogress.CKPT_NAME).read_text())
        assert 'Source/f001.f90' in ckpt['clean']


class TestPublishIsObservabilityOnly:
    def test_publish_failure_does_not_stop_the_run(self, tmp_path, monkeypatch):
        """A page that cannot be written must never fail a conversion run.

        The guard lives at the CALL SITE (edd_load_state), not inside
        _progress_publish — so this drives the real call path.
        """
        root, ctx = _publish_fixture(tmp_path)
        monkeypatch.setattr(webprogress, 'publish_web',
                            lambda *a, **k: (_ for _ in ()).throw(
                                OSError('disk full')))
        # edd_load_state does much more than publish; call the guarded block
        # directly by re-running it against a state file that exists.
        ctx.state_path.parent.mkdir(parents=True, exist_ok=True)
        ctx.save()
        assert edd_mods.edd_load_state(ctx) == NEXT, (
            'a failed progress publish must not abort the state load')

    def test_load_state_publishes_the_page(self, tmp_path):
        """The happy path: loading state is what puts the page on disk."""
        root = tmp_path / 'dummy'
        generate_dummy_project(root, n_files=20)
        ctx = EddContext(config.load_config(root / 'dummy.json'), _Args())
        assert edd_mods.edd_load_state(ctx) == NEXT
        for name in (webprogress.GRAPH_NAME, webprogress.EVENTS_NAME,
                     webprogress.HTML_NAME):
            assert (root / name).exists(), f'{name} was not published'
