"""Config loading, EDD tuning knobs, external script resolution.

The config JSON schema is identical to v1 (``source_dirs`` / ``target_dir``
/ ``build_script`` / ``benchmark_script`` / ``setup_script`` / ``fc`` /
``pipeline_args`` / ``include_dirs`` / ``jobs``), plus the root
``config.json`` ``edd`` section for retry/fix tuning.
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
def load_config(config_path: Path) -> dict:
    """Load project config JSON, resolve paths relative to its directory."""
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
    cfg['source_dirs'] = [resolve(d) for d in cfg.get('source_dirs', [])]
    cfg['include_dirs'] = [resolve(d) for d in cfg.get('include_dirs', [])]
    if cfg.get('compile_commands'):
        cfg['compile_commands'] = resolve(cfg['compile_commands'])
    cfg.setdefault('fc', 'gfortran')
    cfg.setdefault('pipeline_args', [])
    cfg.setdefault('module_dirs', [])
    _apply_codegen_conversion_flags(cfg)
    return cfg


def _apply_codegen_conversion_flags(cfg: dict) -> None:
    """Add the pipeline flags implied by the project's reference FFLAGS.

    A Fortran flag that changes CODE GENERATION (-fno-automatic,
    -finit-local-zero) has to be applied on the conversion side too, or the
    generated C++ stops matching the reference binary.  The reference
    flags live in the project's ``build_script`` module — one authority;
    this shares the derivation with the skills' convert_project loader
    rather than keeping a second list, which is how the two drifted.

    Best-effort: a config without a resolvable ``build_script`` keeps the
    ``pipeline_args`` it declares.
    """
    cfg_dir = cfg.get('_config_dir')
    rel = cfg.get('build_script')
    if not cfg_dir or not rel:
        return
    path = Path(cfg_dir) / rel
    if not path.exists():
        return
    try:
        import convert_project  # skills/convert scripts (see edd/__init__)
        derive = convert_project.derived_codegen_flags
    except (ImportError, AttributeError):
        return
    args = cfg['pipeline_args']
    for flag in derive(path):
        if flag not in args:
            args.append(flag)


def resolve_script(path_str: str, cfg: dict) -> Path:
    """Resolve a script path from config (relative to config dir)."""
    p = Path(path_str)
    if p.is_absolute():
        return p
    return cfg.get('_config_dir', PROJECT_ROOT) / p


# ── External scripts ──────────────────────────────────────────
def import_builder(cfg: dict):
    """Import the build script module from cfg['build_script'].

    Contract (same as v1): the module must export ``BINARY_NAME`` and
    ``_get_flags`` / ``_setup_build_dir`` / ``_build_fort`` / ``_build_mixed``
    / ``_regenerate_makefiles``.
    """
    script = cfg.get('build_script')
    if not script:
        log.action("config must specify 'build_script'", action=Action.ERROR)
        sys.exit(1)
    script_path = resolve_script(script, cfg)
    sys.path.insert(0, str(script_path.parent))
    mod = importlib.import_module(script_path.stem)
    if not hasattr(mod, 'BINARY_NAME'):
        mod.BINARY_NAME = 'nastran'
    return mod


def benchmark_script_path(cfg: dict) -> Path:
    script = cfg.get('benchmark_script')
    if not script:
        log.action("config must specify 'benchmark_script'",
                   action=Action.ERROR)
        sys.exit(1)
    return resolve_script(script, cfg)


def run_setup_if_needed(cfg: dict) -> None:
    """Run setup_script if any source_dir is missing or empty."""
    script = cfg.get('setup_script')
    if not script:
        return
    for sd in cfg.get('source_dirs', []):
        d = Path(sd)
        if not d.exists() or not any(d.iterdir()):
            break
    else:
        return  # all source dirs present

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
