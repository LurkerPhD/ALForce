"""EddContext — the shared mutable state of one EDD run.

Everything the blocks need lives here: resolved paths, config, stem status,
fix-attempt counters, processed count.  This replaces v1's module-level
globals and nested closures (``_save`` / ``_fmt_stats``).
"""


import shutil
from pathlib import Path

from src.build_plan import instance_tree
from . import builder_seam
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

        # Tuning + builder.  The SEAM decides which builder, so a caller
        # cannot tell whether this corpus is onboarded: a config that
        # describes its build as data gets the generic implementation, and
        # one that still carries a Python module keeps it until it is
        # onboarded.  Reaching for `import_builder` here instead would make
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
        self.fix_attempts: dict[str, int] = {}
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
        return not any(v == st.STATE_WIP for v in self.stem_status.values())

    def stats_line(self) -> str:
        from .count import StemStats
        return StemStats.from_status(self.stem_status).line()

    def pass_wip_set(self) -> set[str]:
        return {s for s, v in self.stem_status.items()
                if v in (st.STATE_PASS, st.STATE_WIP)}

    def purge_build_test_dirs(self) -> None:
        """Conditionally remove stale build_test_v2_* dirs.

        Original policy purged every build_test dir on every EDD start to
        keep gap verification free of cross-config leftovers.  That
        concern is now handled at the precise site (verify.py consults
        only active v2 build dirs; test.py/runner purge conditionally on
        a test-set change).  We only purge a v2 dir when it is STALE —
        older than the newest src/ or runtime header change — so a fresh
        build dir survives for ninja/CMake incremental reuse.  Never
        touches v1 ``build_test_*`` dirs (runner.py:252).
        """
        newest_src = _newest_src_mtime()
        for bd in PROJECT_ROOT.glob('build_test_v2_*'):
            if not bd.is_dir():
                continue
            if newest_src is not None and _dir_mtime(bd) > newest_src:
                continue  # build dir is fresh — keep it for incremental reuse
            shutil.rmtree(bd)
            log.action(f"Purged {bd.name}", action=Action.PURGE)

    def clean_log_dir(self) -> None:
        if self.log_dir.exists():
            shutil.rmtree(self.log_dir)
            log.action(f"Cleaned {self.log_dir}", action=Action.PURGE)


def _newest_src_mtime() -> float | None:
    """mtime of the newest file under src/ (compiler + runtime headers).

    Used to decide whether a build_test dir is stale: anything older than
    the newest src/ change may hold a conversion produced by outdated
    code and is a purge candidate.  Returns None when src/ is absent.
    """
    src = PROJECT_ROOT / 'src'
    if not src.is_dir():
        return None
    newest = 0.0
    for p in src.rglob('*'):
        if p.is_file():
            try:
                newest = max(newest, p.stat().st_mtime)
            except OSError:
                pass
    return newest or None


def _dir_mtime(path: Path) -> float:
    """Newest child-file mtime under *path* — the real signal of when the
    build products were last generated (builds write child files, not the
    dir entry itself)."""
    newest = 0.0
    try:
        for p in path.rglob('*'):
            if p.is_file():
                try:
                    newest = max(newest, p.stat().st_mtime)
                except OSError:
                    pass
    except OSError:
        return 0.0
    return newest or 0.0
