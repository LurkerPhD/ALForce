"""Config loading, EDD tuning knobs, external script resolution.

The config carries where the corpus's private PROTOCOL is (``protocol``,
plus ``tree_root`` for its ``${TREE}`` placeholder) and the deployment facts
a protocol cannot: ``target_dir`` / ``setup_script`` /
``fc`` / ``pipeline_args`` / ``include_dirs`` / ``jobs``.  The v1 keys
``source_dirs`` and ``build_script`` are gone — a directory scan cannot say
what the build compiles, and a corpus's own Python build module is no longer
how anything is built (``edd/builder_seam.py`` -> ``generic_builder``, from
the protocol alone).
"""


import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from alcorpora.verify import log
from alcorpora.verify.log import Action
from alcorpora.verify.log import C

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# ── EDD tuning (root config.json "edd" section) ───────────────
RETRY_RESET_STATES_DEFAULT = ('WIP', 'BUILD_FAIL', 'CRASHED',
                              'DIFF', 'SLOW', 'TIMEOUT')
# F2C_FAIL is a CONVERSION failure (the unit produced no .cpp), not a build or
# benchmark one, but it is the same kind of gap and is repaired by the same
# flow: edd_fix_f2c_failures cycles every F2C_FAIL stem through it after the
# whole-corpus conversion.  Leaving it out made "the conversion could not
# translate this unit" a state nobody ever acted on.
FIX_TRIGGER_STATES_DEFAULT = ('BUILD_FAIL', 'CRASHED', 'DIFF', 'SLOW',
                              'TIMEOUT', 'F2C_FAIL')


@dataclass
class Tuning:
    """Effective EDD tuning values; falls back to defaults per key."""
    retry_reset_states: tuple[str, ...] = RETRY_RESET_STATES_DEFAULT
    fix_trigger_states: tuple[str, ...] = FIX_TRIGGER_STATES_DEFAULT
    max_fix_attempts: int = 3
    max_verify_retries: int = 3

    @classmethod
    def load(cls) -> 'Tuning':
        try:
            root_cfg = load_root_config(PROJECT_ROOT, missing_ok=True)
        except (OSError, RuntimeError, ValueError):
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


def fix_attempt_budget(override: int | None = None) -> int:
    """Resolve once on the client so Temporal replay never reads local config."""
    if override is None:
        return Tuning.load().max_fix_attempts
    if override < 1:
        raise ValueError('--max-fix-attempts must be positive')
    return override


def deep_merge_config(base: dict, override: dict) -> dict:
    """Deep-merge sparse *override* onto *base* (``default_config`` -> ``config``)."""
    merged = dict(base)
    for k, v in override.items():
        if k == 'agent' and isinstance(v, list) and isinstance(merged.get(k), list):
            if not v:
                merged[k] = []
                continue
            by_idx: dict[str, int] = {}
            out_agents = [dict(p) if isinstance(p, dict) else p for p in merged[k]]
            for idx, item in enumerate(out_agents):
                if isinstance(item, dict) and item.get('name'):
                    by_idx[str(item['name'])] = idx
            for ov_item in v:
                if isinstance(ov_item, dict) and ov_item.get('name'):
                    nm = str(ov_item['name'])
                    if nm in by_idx:
                        out_agents[by_idx[nm]] = dict(ov_item)
                    else:
                        by_idx[nm] = len(out_agents)
                        out_agents.append(dict(ov_item))
                else:
                    out_agents.append(ov_item)
            merged[k] = out_agents
        elif isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = deep_merge_config(merged[k], v)
        else:
            merged[k] = v
    return merged


def root_config_layers(root: Path = PROJECT_ROOT) -> list[Path]:
    """Return existing root config layers from lowest to highest precedence."""
    layers: list[Path] = []
    for rel in (
        Path('configs') / 'default_config.json',
        Path('configs') / 'config.json',
        Path('config.json'),
    ):
        cand = root / rel
        if cand.is_file():
            layers.append(cand)
    return layers


def root_config_path(root: Path = PROJECT_ROOT) -> Path:
    """Locate highest-precedence config path at *root* or ``<root>/configs/``."""
    for rel in (
        Path('config.json'),
        Path('configs') / 'config.json',
        Path('configs') / 'default_config.json',
    ):
        cand = root / rel
        if cand.is_file():
            return cand
    return root / 'configs' / 'default_config.json'


def load_root_config(root: Path = PROJECT_ROOT, *, missing_ok: bool = False) -> dict:
    """Load and deep-merge ``default_config.json`` with sparse ``config.json`` overrides."""
    layers = root_config_layers(root)
    if not layers:
        if missing_ok:
            return {}
        raise FileNotFoundError(root / 'configs' / 'default_config.json')
    merged: dict = {}
    for layer in layers:
        try:
            raw = json.loads(layer.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f'Failed to load config from {layer}: {exc}') from exc
        if not isinstance(raw, dict):
            raise RuntimeError(f'Failed to load config from {layer}: root must be a JSON object')
        merged = deep_merge_config(merged, raw) if merged else raw
    return merged


def load_flow_config(root: Path = PROJECT_ROOT) -> dict:
    """Load the effective ``flow`` runtime control section from *root*."""
    try:
        raw = load_root_config(root, missing_ok=True)
    except RuntimeError:
        return {}
    flow = raw.get('flow')
    return dict(flow) if isinstance(flow, dict) else {}


def load_tdd_flow_policy(root: Path = PROJECT_ROOT) -> dict:
    """Load normalized runtime policy for ``TddWorkflow`` checkpoints."""
    flow = load_flow_config(root)
    tdd = flow.get('tdd') if isinstance(flow.get('tdd'), dict) else {}
    cr = tdd.get('codereview') if isinstance(tdd.get('codereview'), dict) else {}
    rep = tdd.get('repair_test_case') if isinstance(tdd.get('repair_test_case'), dict) else {}

    cr_enabled = cr.get('enabled') if isinstance(cr.get('enabled'), bool) else False
    raw_max = cr.get('max_rejects')
    cr_max_rejects = (
        raw_max
        if isinstance(raw_max, int) and not isinstance(raw_max, bool) and raw_max >= 1
        else 2
    )
    rep_enabled = rep.get('enabled') if isinstance(rep.get('enabled'), bool) else True
    return {
        'codereview_enabled': cr_enabled,
        'codereview_max_rejects': cr_max_rejects,
        'repair_test_case_enabled': rep_enabled,
    }


def load_edd_flow_policy(root: Path = PROJECT_ROOT) -> dict:
    """Load normalized runtime policy for ``EddWorkflow`` checkpoints."""
    flow = load_flow_config(root)
    edd = flow.get('edd') if isinstance(flow.get('edd'), dict) else {}
    sb = edd.get('sweep_benchmark') if isinstance(edd.get('sweep_benchmark'), bool) else None
    raw_rm = edd.get('runtime_mode')
    rm = (
        raw_rm.strip().lower()
        if isinstance(raw_rm, str) and raw_rm.strip().lower() in ('bisect', 'stem')
        else ''
    )
    return {
        'sweep_benchmark': sb,
        'runtime_mode': rm,
    }


def resolve_corpus_config_path(config_arg: str | Path, root: Path = PROJECT_ROOT) -> Path:
    """Resolve a corpus config path (explicit path, cwd, or ``<root>/configs/``)."""
    p = Path(config_arg)
    if p.exists() or p.is_absolute():
        return p
    in_configs = root / 'configs' / p
    if in_configs.exists():
        return in_configs
    return p


def _config_base_dir(config_path: Path) -> Path:
    """Base directory for relative paths in *config_path* (handles ``configs/``)."""
    parent = config_path.resolve().parent
    if parent == PROJECT_ROOT / 'configs':
        return PROJECT_ROOT
    return parent


# ── Config loading ────────────────────────────────────────────
def load_config(config_path: Path, *,
                resolve_plan_now: bool = True) -> dict:
    """Load project config JSON, resolve paths relative to its directory.

    *resolve_plan_now*: resolve the corpus plan as part of loading.  That is
    the right default — every driver reads the plan and nothing after the
    front end re-parses the config.  It is also EARLY: the plan is read from
    the corpus's private protocol, and a flow that rebuilds a purged
    ``build_<corpus>`` needs its setup to have produced that protocol first,
    so a caller that runs before its inputs exist passes ``False`` and
    resolves later via :func:`ensure_plan`.  Ordering is the whole point,
    hence an explicit switch rather than a silent fallback: a consumer that
    resolves from the raw config is one that will eventually disagree with
    the front end about the plan.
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
    cfg['_config_dir'] = _config_base_dir(config_path)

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
        # The protocol IS a compile database, so it is kept under that name as
        # well: the pipeline's discover step takes its per-file facts from
        # `--compile-commands`, and `convert_project.run_pipeline` reads them
        # from there.  Not a second input channel — the same file, projected
        # back to the role `convert_project.load_project_config` gives it, so
        # the incremental flow's conversions carry the build's flags too.
        # (Measured before this: 018-arpack-ng's EDD manifest held 99 files
        # and not one `flags` entry, so fixed_format/int_width/defines were
        # silently absent from every incremental conversion.)
        cfg['compile_commands'] = cfg['protocol']
    # `tree_root` (the build tree), `runtime_include` (the repo's src/) and
    # `corpus_root` (the corpus checkout the protocol sits beside) are
    # declared RELATIVE to the config — which lives at the repo root — so the
    # committed config carries no machine-specific path.  Resolved here, the
    # one place every other path the corpus declares is resolved, so no reader
    # downstream sees a relative one.  (`cpp_root` is NOT resolved here: it is
    # `${TREE}`-anchored, and prefixing it with the config dir would corrupt
    # the placeholder.  `corpus_root` is the opposite case — it is what
    # `${CORPUS}` EXPANDS TO and never carries a placeholder itself, so it
    # resolves like `tree_root`, and it must: the benchmark side reads it
    # straight off the cfg (`alcorpora.verify.reference.plan_env`:
    # `Path(cfg['corpus_root'])`, with no config dir to join), where a
    # relative value would resolve against whatever cwd the run had.)
    for key in ('tree_root', 'runtime_include', 'corpus_root'):
        if cfg.get(key):
            cfg[key] = resolve(cfg[key])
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
    from scripts_v2.build_plan import resolve as resolve_plan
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
    from scripts_v2.build_plan import resolve as resolve_plan
    resolve_plan(ctx.cfg)


def discover_configs(root: Path | None = None) -> list[dict]:
    """Every corpus this checkout describes, one entry per ``f2c_*.json``.

    The set of corpora is discovered, never enumerated: a caller that listed
    them by name would have to be edited to add a corpus, and layer 2 must not
    know any corpus by name.  Each entry carries the identity a tool needs
    without a plan::

        {'path', 'id', 'stem', 'binary_name', 'tree_root', 'protocol'}

    ``id`` is the corpus's ``binary_name`` — the key that names its artifacts
    (``<id>_curr`` et al.) — and its tree/binary products are what the caller
    distinguishes a directory-of-tests corpus from a single-binary one by,
    reading the protocol when it needs to.  ``tree_root`` and ``protocol`` are
    resolved relative to the config's directory (the repo root), exactly as
    :func:`load_config` resolves them, so a committed config carries no
    machine-specific path.  Malformed files sort last and are skipped rather
    than raising: discovery is a convenience over the filesystem, not a
    validator.
    """
    base = root or PROJECT_ROOT
    candidates: list[Path] = []
    seen_names: set[str] = set()
    for scan_dir in (base, base / 'configs'):
        if not scan_dir.is_dir():
            continue
        for p in sorted(scan_dir.glob('f2c_*.json')):
            if p.name not in seen_names:
                seen_names.add(p.name)
                candidates.append(p)
    out = []
    for path in sorted(candidates, key=lambda p: p.name):
        try:
            cfg = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(cfg, dict) or 'tree_root' not in cfg:
            continue
        cdir = _config_base_dir(path)
        tree_root = Path(cfg['tree_root'])
        proto = cfg.get('protocol')
        out.append({
            'path': path,
            'stem': path.stem,
            'id': cfg.get('binary_name') or path.stem,
            'binary_name': cfg.get('binary_name', ''),
            'tree_root': tree_root if tree_root.is_absolute() else cdir / tree_root,
            'protocol': (Path(proto) if Path(proto).is_absolute() else cdir / proto)
                        if proto else None,
        })
    return out



def resolve_script(path_str: str, cfg: dict) -> Path:
    """Resolve a script path from config (relative to config dir)."""
    p = Path(path_str)
    if p.is_absolute():
        return p
    return cfg.get('_config_dir', PROJECT_ROOT) / p


# ── External scripts ──────────────────────────────────────────
# The builder contract.  Every corpus described by a protocol gets the SAME
# implementation (`edd/generic_builder.py`), so this is no longer a checklist
# a corpus's Python module is validated against nor a fallback loader — the
# three per-corpus builder modules are deleted.  It is kept as the NAMES the
# generic builder exports, and the tests that pin its one signature read it
# here rather than restating the list.
#
# ``_stem_compiled_as_cpp`` answers "did this stem actually build from its
# .cpp in THIS tree?" — the question the false-clean guard asks.  The answer
# depends on the corpus's build layout, which the generic builder reads from
# the layout the protocol describes rather than from a per-corpus module.
BUILDER_CONTRACT = ('BINARY_NAME', '_get_flags', '_setup_build_dir',
                    '_build_fort', '_build_mixed', '_regenerate_makefiles',
                    '_stem_compiled_as_cpp')


def run_setup_if_needed(cfg: dict) -> None:
    """Run ``setup_script`` so the corpus is COMPLETE, not merely present.

    The setup script is not only what fetches the corpus: it is also what
    keeps it usable — NASTRAN-95's Linux portability patches and its timing
    constants, MYSTRAN's CMake-generated headers.  Those are qualities of the
    tree, not of the checkout, and a tree can be present and incomplete at the
    same time (measured: wiping MYSTRAN's build tree left it without
    ``Binaries/METIS/include/metis.h`` and ``superlu_config.h``, and the
    rebuild died on both).

    So this does NOT skip when the corpus root exists.  It used to, and that
    made every such fix unreachable on the path the gate actually takes: the
    script ran once, on the first download, and never again.  Running it is
    cheap when everything is there — each of its steps checks for its own
    target first — and it is the only place that knows what "complete" means.
    """
    script = cfg.get('setup_script')
    if not script:
        return
    script_path = resolve_script(script, cfg)
    # Declared arguments, paths resolved the same way the script's own path
    # is (relative to the config's directory).  A corpus's setup takes its
    # per-corpus data by argument rather than by a script of its own, so one
    # generic script serves every corpus.
    args = [resolve_script(a, cfg) if a.endswith(('.json', '.sh', '.py'))
            else a for a in (cfg.get('setup_args') or ())]
    if not script_path.exists():
        log.action(f"{C['yellow']}WARNING:{C['reset']} setup_script not found: "
                   f"{script_path}", action=Action.INFO)
        return
    log.action(f"运行 setup_script: {script_path.name} ...",
               action=Action.INFO)
    result = subprocess.run([sys.executable, str(script_path), *args],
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
