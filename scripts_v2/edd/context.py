"""EddContext — the shared mutable state of one EDD run.

Everything the blocks need lives here: resolved paths, config, stem status,
fix-attempt counters, processed count.  This replaces v1's module-level
globals and nested closures (``_save`` / ``_fmt_stats``).
"""


import shutil
from pathlib import Path

from . import config as cfg_mod
from . import state as st
from . import log
from .log import Action

PROJECT_ROOT = Path(__file__).resolve().parents[2]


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
        self.origin_dir = self.target_dir / f'origin_{mode}'

        # Tuning + builder
        self.tuning = cfg_mod.Tuning.load()
        self.builder = cfg_mod.import_builder(cfg)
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
        self.fix_attempts: dict[str, int] = {}
        self.n_processed = 0
        # MODULE/USE dependency index, built after f2c_state is loaded.
        self.deps = None
        self.dep_order = None

    # ── Convenience wrappers ──────────────────────────────────
    def save(self) -> None:
        st.save_state(self.state_path, self.stem_status)

    def is_baseline(self) -> bool:
        return not any(v == st.STATE_WIP for v in self.stem_status.values())

    def stats_line(self) -> str:
        from .count import StemStats
        return StemStats.from_status(self.stem_status).line()

    def pass_wip_set(self) -> set[str]:
        return {s for s, v in self.stem_status.items()
                if v in (st.STATE_PASS, st.STATE_WIP)}

    def purge_build_test_dirs(self) -> None:
        """Remove stale build_test* dirs so gap verification never sees
        ***Failed leftovers from previous runs with other FC/int8 configs."""
        for bd in PROJECT_ROOT.glob('build_test*'):
            if bd.is_dir():
                shutil.rmtree(bd)
                log.action(f"Purged {bd.name}", action=Action.INFO)

    def clean_log_dir(self) -> None:
        if self.log_dir.exists():
            shutil.rmtree(self.log_dir)
            log.action(f"Cleaned {self.log_dir}", action=Action.INFO)
