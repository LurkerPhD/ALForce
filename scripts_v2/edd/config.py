"""Config loading, EDD tuning knobs, external script resolution.

The config carries where the corpus's private PROTOCOL is (``protocol``,
plus ``tree_root`` for its ``${TREE}`` placeholder) and the deployment facts
a protocol cannot: ``target_dir`` / ``benchmark_script`` / ``setup_script`` /
``fc`` / ``pipeline_args`` / ``include_dirs`` / ``jobs``.  The v1 keys
``source_dirs`` and ``build_script`` are gone — a directory scan cannot say
what the build compiles, and the per-corpus builders were replaced by the
protocol-driven one.
"""


import importlib
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import log
from .log import Action
from .log import C

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# ── EDD tuning (root config.json "edd" section) ───────────────
RETRY_RESET_STATES_DEFAULT = ('WIP', 'BUILD_FAIL', 'CRASHED',
                              'DIFF', 'SLOW', 'TIMEOUT')
FIX_TRIGGER_STATES_DEFAULT = ('BUILD_FAIL', 'CRASHED', 'DIFF', 'SLOW', 'TIMEOUT')


@dataclass
class Tuning:
    """Effective EDD tuning values; falls back to defaults per key."""
    retry_reset_states: tuple[str, ...] = RETRY_RESET_STATES_DEFAULT
    fix_trigger_states: tuple[str, ...] = FIX_TRIGGER_STATES_DEFAULT
    max_fix_attempts: int = 2
    max_verify_retries: int = 3

    @classmethod
    def load(cls) -> 'Tuning':
        try:
            root_cfg = json.loads((PROJECT_ROOT / 'config.json').read_text())
        except (OSError, json.JSONDecodeError):
            return cls()
        t = cls()
        edd = root_cfg.get('edd')
        if not isinstance(edd, dict):
            return t
        if isinstance(edd.get('retry_reset_states'), (list, tuple)) \
                and edd['retry_reset_states']:
            t.retry_reset_states = tuple(edd['retry_reset_states'])
        if isinstance(edd.get('fix_trigger_states'), (list, tuple)) \
                and edd['fix_trigger_states']:
            t.fix_trigger_states = tuple(edd['fix_trigger_states'])
        for key, attr in (('max_fix_attempts', 'max_fix_attempts'),
                          ('max_verify_retries', 'max_verify_retries')):
            v = edd.get(key)
            if isinstance(v, int) and not isinstance(v, bool) and v > 0:
                setattr(t, attr, v)
        return t


# ── Config loading ────────────────────────────────────────────
def load_config(config_path: Path, *,
                resolve_plan_now: bool = True) -> dict:
    """Load project config JSON, resolve paths relative to its directory.

    *resolve_plan_now*: resolve the corpus plan as part of loading.  That is
    the right default — every driver reads the plan and nothing after the
    front end re-parses the config.  It is also EARLY: for a corpus whose
    plan comes from a compile database (LAPACK), the database is a build
    artifact that does not exist until the reference build has run, so a
    caller that builds before it converts passes ``False`` and resolves
    later via :func:`ensure_plan`.  Ordering is the whole point, hence an
    explicit switch rather than a silent fallback: a consumer that resolves
    from the raw config is one that will eventually disagree with the front
    end about the plan.
    """
    if not config_path.exists():
        log.action(f"config not found: {config_path}", action=Action.ERROR)
        sys.exit(1)
    try:
        cfg = json.loads(config_path.read_text())
    except json.JSONDecodeError as e:
        log.action(f"config {config_path} is not valid JSON: {e}",
                   action=Action.ERROR)
        sys.exit(1)
    cfg['_config_dir'] = config_path.resolve().parent

    if 'target_dir' in cfg:
        cfg['target_dir'] = Path(cfg['target_dir']).resolve()
    else:
        cfg['target_dir'] = cfg['_config_dir']

    def resolve(p):
        return str(cfg['_config_dir'] / p) if not Path(p).is_absolute() else p
    cfg['include_dirs'] = [resolve(d) for d in cfg.get('include_dirs', [])]
    # The protocol is the corpus's ONE description, so it is resolved like any
    # other path the corpus declares.  `source_dirs` and `compile_commands`
    # are gone: the former was a scan that could disagree with the build, the
    # latter a bare database the build cannot be produced from.
    if cfg.get('protocol'):
        cfg['protocol'] = resolve(cfg['protocol'])
    # `fc` is deliberately NOT defaulted here.  The front end is the only
    # place the compile database is parsed, and it answers `fc` from the
    # database's own compiler field before falling back to a default — so
    # defaulting it here would pre-empt that answer and hand the front end a
    # config that looks like it declared `gfortran`.  (A guard test forbids
    # this module from parsing the database, so the answer cannot come from
    # here either way.)  Downstream readers all run after `resolve`.
    cfg.setdefault('pipeline_args', [])
    cfg.setdefault('module_dirs', [])
    if not resolve_plan_now:
        return cfg
    # The front end resolves the corpus ONCE, here.  Everything downstream —
    # the state keys, the dependency index, the emitter's placement — reads
    # the plan this adds, so nothing after this point parses the config JSON
    # or the compile database again.
    from src.build_plan import resolve as resolve_plan
    return resolve_plan(cfg)


def ensure_plan(ctx) -> None:
    """Resolve the corpus plan if it has not been resolved yet.

    For a deferred-resolution run (see :func:`load_config`): the plan is
    resolved once, here, at the point the caller knows its inputs exist.
    Idempotent — a second call is a no-op, because the front end resolves ONCE
    and every later reader must see the same answer.
    """
    if 'sources' in ctx.cfg:
        return
    from src.build_plan import resolve as resolve_plan
    resolve_plan(ctx.cfg)



def resolve_script(path_str: str, cfg: dict) -> Path:
    """Resolve a script path from config (relative to config dir)."""
    p = Path(path_str)
    if p.is_absolute():
        return p
    return cfg.get('_config_dir', PROJECT_ROOT) / p


# ── External scripts ──────────────────────────────────────────
# The build-script contract.  A corpus supplies these; the harness uses them
# and knows nothing else about the corpus.  Checked at import so a corpus that
# is missing one fails here, by name, instead of at some later call site.
#
# ``_stem_compiled_as_cpp`` answers "did this stem actually build from its
# .cpp in THIS tree?" — the question the false-clean guard asks.  It belongs
# to the corpus because the answer depends on that corpus's build layout: a
# CMake overlay (MYSTRAN), a source overlay with a different directory name
# (LAPACK uses src_overlay/SRC, not src_overlay/Source), hand-written
# Makefiles over mis/mds/bd (NASTRAN-95).  The harness cannot guess it, and
# a hardcoded guess silently answers "not applicable -> verified" for every
# corpus whose layout differs.
BUILDER_CONTRACT = ('BINARY_NAME', '_get_flags', '_setup_build_dir',
                    '_build_fort', '_build_mixed', '_regenerate_makefiles',
                    '_stem_compiled_as_cpp')


def import_builder(cfg: dict):
    """Import the build script module from cfg['build_script'].

    Contract: the module must export every name in :data:`BUILDER_CONTRACT`.
    A missing one is an error naming the corpus module and the gap — it is
    NOT defaulted.  (This used to fall back to ``BINARY_NAME = 'nastran'``,
    a corpus name baked into the generic loader: a new corpus that forgot to
    declare its binary silently inherited NASTRAN's and failed much later,
    pointing at the wrong file.)
    """
    script = cfg.get('build_script')
    if not script:
        log.action("config must specify 'build_script'", action=Action.ERROR)
        sys.exit(1)
    script_path = resolve_script(script, cfg)
    sys.path.insert(0, str(script_path.parent))
    mod = importlib.import_module(script_path.stem)
    missing = [n for n in BUILDER_CONTRACT if not hasattr(mod, n)]
    if missing:
        log.action(f"build script {script_path.name} does not implement the "
                   f"builder contract — missing: {', '.join(missing)}",
                   action=Action.ERROR)
        sys.exit(1)
    return mod


def benchmark_script_path(cfg: dict) -> Path:
    script = cfg.get('benchmark_script')
    if not script:
        log.action("config must specify 'benchmark_script'",
                   action=Action.ERROR)
        sys.exit(1)
    return resolve_script(script, cfg)


def run_setup_if_needed(cfg: dict) -> None:
    """Run ``setup_script`` when the corpus itself is not present yet.

    The guard is the corpus's own root — ``corpus_root``, the tree the
    CONVERTER measures from — rather than the ``source_dirs`` scan that used
    to stand here.  The question is the same in both spellings ("has this
    corpus been fetched?"), but ``source_dirs`` no longer exists: the
    protocol is the corpus's one description, and it is an output of setup
    rather than an input, so it cannot answer this.
    """
    script = cfg.get('setup_script')
    if not script:
        return
    root = cfg.get('corpus_root')
    if root:
        d = Path(root)
        if d.exists() and any(d.iterdir()):
            return  # the corpus is already here

    script_path = resolve_script(script, cfg)
    if not script_path.exists():
        log.action(f"{C['yellow']}WARNING:{C['reset']} setup_script not found: "
                   f"{script_path}", action=Action.INFO)
        return
    log.action(f"运行 setup_script: {script_path.name} ...",
               action=Action.INFO)
    result = subprocess.run([sys.executable, str(script_path)],
                            cwd=PROJECT_ROOT, capture_output=True, text=True)
    if result.stdout:
        for line in result.stdout.splitlines():
            log.raw(f"  {line}")
    if result.returncode != 0:
        log.action("setup_script 失败", action=Action.ERROR)
        if result.stderr:
            log.raw(f"  {result.stderr[:500]}")
        sys.exit(1)
    log.action(f"{C['green']}setup OK{C['reset']}", action=Action.INFO)
