"""EddContext — the shared mutable state of one EDD run.

Everything the blocks need lives here: resolved paths, config, stem status,
fix-attempt counters, processed count.  This replaces v1's module-level
globals and nested closures (``_save`` / ``_fmt_stats``).
"""


import shutil
from pathlib import Path

from scripts_v2.build_plan import instance_tree
from . import builder_seam
from . import config as cfg_mod
from . import state as st
from . import store
from alcorpora.verify import log
from alcorpora.verify.log import Action


class _PersistentFixAttempts(dict[str, int]):
    """``dict[str, int]`` backed by ``stems.fix_attempts`` in the domain store.

    Preloads existing attempt counts from the database when it exists and
    persists every mutation immediately so retry budgets survive restarts.
    """

    def __init__(self, state_path: Path):
        self._state_path = Path(state_path)
        db_path = store.db_path_for_artifact(self._state_path)
        initial: dict[str, int] = {}
        if db_path.exists():
            s = store.get_store(db_path)
            corpus = store.corpus_name_for_state_path(self._state_path)
            initial = s.stems.get_fix_attempts(corpus)
        super().__init__(initial)

    def _store_and_corpus(self) -> tuple[store.Store, str]:
        return (
            store.get_store(store.db_path_for_artifact(self._state_path)),
            store.corpus_name_for_state_path(self._state_path),
        )

    def __setitem__(self, key: str, value: int) -> None:
        val = int(value)
        super().__setitem__(key, val)
        s, corpus = self._store_and_corpus()
        s.stems.set_fix_attempt(corpus, key, val)

    def __delitem__(self, key: str) -> None:
        super().__delitem__(key)
        s, corpus = self._store_and_corpus()
        s.stems.set_fix_attempt(corpus, key, 0)

    def pop(self, key: str, *args):
        existed = key in self
        res = super().pop(key, *args)
        if existed:
            s, corpus = self._store_and_corpus()
            s.stems.set_fix_attempt(corpus, key, 0)
        return res

    def clear(self) -> None:
        super().clear()
        db_path = store.db_path_for_artifact(self._state_path)
        if db_path.exists():
            s, corpus = self._store_and_corpus()
            s.stems.reset_fix_attempts(corpus)

    def update(self, *args, **kwargs) -> None:
        items = dict(*args, **kwargs)
        for k, v in items.items():
            self[k] = v

    def setdefault(self, key: str, default: int = 0) -> int:
        if key not in self:
            self[key] = default
        return self[key]


class EddContext:
    """One EDD run: paths, config, stem status, counters, helpers."""

    def __init__(self, cfg: dict, args):
        self.cfg = cfg
        self.args = args

        # Paths
        self.target_dir = cfg['target_dir']
        self.cpp_candidates = self.target_dir / 'cpp_candidates'
        self.build_curr = self.target_dir / 'curr'
        self.build_latest = self.target_dir / 'latest'
        self.log_dir = self.target_dir / 'f2c_log'
        self.state_path = self.target_dir / st.STATE_FILE
        # Project-declared Fortran module output dirs, relative to build_curr.
        self.module_dirs = [Path(p) for p in cfg.get('module_dirs', [])]
        mode = getattr(args, 'mode', 'debug')
        # The ORIGIN instance — the corpus's own build, the baseline every
        # flip is compared against.  Its name is the corpus's when the config
        # says so, because the onboard skill captures its protocol from an
        # ALREADY-BUILT tree and that tree is the one the protocol's paths
        # point into: a relative `-I`, a header under `Binaries/`, a third
        # party library.  Naming a different directory here would leave those
        # absolute paths pointing at a tree the flow no longer maintains —
        # and the fix is not to rewrite them but to agree on the directory.
        #
        # Deriving the origin this way also makes the two names THE SAME
        # directory rather than two directories that happen to hold the same
        # build, which is what lets a purged `build_<corpus>` be rebuilt
        # without the protocol's paths going stale.
        declared = cfg.get('origin_instance')
        self.origin_dir = (instance_tree(self.target_dir, declared, mode)
                           if declared else self.target_dir / f'origin_{mode}')

        # Tuning + builder.  The SEAM hands back the ONE builder every
        # onboarded corpus uses — the generic implementation, from the
        # corpus's protocol.  Reaching for a corpus module here would make
        # every call site corpus-specific again, which is how three builders
        # came to exist.
        self.tuning = cfg_mod.Tuning.load()
        self.builder = builder_seam.builder_for(
            cfg, target_dir=Path(self.target_dir), args=args)
        self.fflags, self.cxxflags = self.builder._get_flags(args.mode)

        # Strategy
        self.strategy = getattr(args, 'strategy', 'overwrite')
        self.incr = self.strategy in ('overwrite', 'rotate')
        self.use_latest = (self.strategy == 'rotate')
        self.keep_going = getattr(args, 'keep_going', False)
        self.fix = getattr(args, 'fix', False)
        self.advance = getattr(args, 'advance', None)

        # Mutable run state
        self.stem_status: dict[str, str] = {}
        self.fix_attempts: dict[str, int] = _PersistentFixAttempts(self.state_path)
        self.n_processed = 0
        # MODULE/USE dependency index, built after f2c_state is loaded.
        self.deps = None
        self.dep_order = None
        # stem key -> Fortran source line count.  Filled by the scheduler
        # (edd_mods builds it for the EDD loop, bisect_mods for the bisect)
        # and read by dependency.layered_groups to order a layer
        # smallest-first.  Declared here so both flows share one field.
        self.stem_line_counts: dict[str, int] = {}

    # ── Convenience wrappers ──────────────────────────────────
    def save(self) -> None:
        st.save_state(self.state_path, self.stem_status)

    def is_baseline(self) -> bool:
        if getattr(self.args, 'all_cpp', False):
            return True
        return not any(v == st.STATE_WIP for v in self.stem_status.values())

    def stats_line(self) -> str:
        from .count import StemStats
        return StemStats.from_status(self.stem_status).line()

    def pass_wip_set(self) -> set[str]:
        return {s for s, v in self.stem_status.items()
                if v in (st.STATE_PASS, st.STATE_WIP)}

    def clean_log_dir(self) -> None:
        if self.log_dir.exists():
            shutil.rmtree(self.log_dir)
            log.action(f"Cleaned {self.log_dir}", action=Action.PURGE)
