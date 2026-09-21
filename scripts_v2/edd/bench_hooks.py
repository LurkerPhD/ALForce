"""Benchmark-corpus hooks — the one place a corpus plugs its own shape in.

The EDD harness must know nothing about any corpus.  It defines a default,
convention-shaped benchmark interface here; a corpus overrides any subset of
it by defining a module-level function of the same name in **its own build
script** (``cfg['build_script']``), which the harness already loads to get
``BINARY_NAME`` / ``_build_fort`` / etc.

Why this exists
---------------
Before this, ``bench.py`` spelled out one corpus's argv inline and branched on
the benchmark script's *name* for another corpus's extra flags::

    cmd = [..., '-x', str(exe_path), '--timeout', '10']
    if 'nastran95' in str(bscript):        # ← corpus name known to the harness
        cmd += ['--max-test-time', '30', '--retry', '3']

Both are the harness knowing corpus internals.  A corpus whose benchmark CLI
is a different shape entirely (a build-dir-and-ctest suite rather than a
single executable) could not be driven at all — its origin generation died
with ``unrecognized arguments``, so it could never produce an origin and
``find_bad_apples`` aborted.

The contract
------------
Every hook receives a :class:`BenchEnv` and is looked up on the corpus module
by name; anything the corpus does not define falls back to the default below.
Defaults are the *convention* shape (single-executable, ``.out`` goldens) and
carry **no corpus identity** — no names, no corpus-specific flags.

    bench_argv(env)        -> list[str]   argv AFTER the benchmark script path
    bench_origin_ready(env)-> bool        does a usable origin already exist?
    bench_save_origin(env) -> int         capture the origin; returns #entries
    bench_parse_cpu(text)  -> float|None  load-immune CPU seconds, if any

``BenchCounts.parse`` (the ``PASS: N`` / ``FAIL`` / ``CRASHED`` / ``TIMEOUT``
vocabulary) is deliberately NOT a hook: that is the *harness's* interface,
which every corpus is required to print, not a corpus detail.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from . import config as cfg_mod


@dataclass(frozen=True)
class BenchEnv:
    """What a hook may need; assembled by the harness, no corpus knowledge."""
    exe: Path                    # benchmark target (a binary, by convention)
    build_dir: Optional[Path]    # the built tree the corpus can point ctest at
    origin_dir: Path             # the golden/reference area being managed
    results_dir: Optional[Path]  # where the run may leave per-test artifacts
    timeout: int
    keep_going: bool
    ok: bool = False             # set for save_origin, after the run


# ── Convention-shaped defaults (no corpus identity) ─────────────

def _default_argv(env: BenchEnv) -> list:
    """The single-executable convention: ``exe`` + baseline + keep-going."""
    argv = ['-x', str(env.exe), '--timeout', str(env.timeout)]
    if env.origin_dir is not None:
        argv += ['--baseline', str(env.origin_dir)]
    if env.keep_going:
        argv += ['-k']
    return argv


def _default_origin_ready(env: BenchEnv) -> bool:
    d = env.origin_dir
    return bool(d is not None and d.exists() and any(d.rglob('*.out')))


def _default_save_origin(env: BenchEnv) -> int:
    """Copy ``*.out`` from the run's results dir into the origin dir."""
    import shutil
    results, origin = env.results_dir, env.origin_dir
    if not results or not results.exists():
        return 0
    n = 0
    for out in results.rglob('*.out'):
        if out.name == 'golden.out':
            continue  # benchmark helper symlink — not a test output
        dst = origin / out.relative_to(results)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(out), str(dst))
        n += 1
    return n


def _default_parse_cpu(text: str) -> Optional[float]:
    """``Total CPU time: N.NNNs`` — the load-immune compute aggregate.

    Returns None when absent, so callers fall back to wall elapsed.  The
    ``Total CPU time =`` spelling is a corpus's OWN per-run output line, not
    this harness's aggregate, and is excluded.
    """
    for line in (text or '').splitlines():
        if 'Total CPU time' not in line:
            continue
        if 'Benchmark Total' in line or line.strip().startswith('Total CPU time ='):
            continue
        try:
            return float(line.split(':')[1].strip().rstrip('s'))
        except (IndexError, ValueError):
            return None
    for line in (text or '').splitlines():
        if 'Benchmark Total CPU time' in line:
            try:
                return float(line.split(':')[1].strip().rstrip('s'))
            except (IndexError, ValueError):
                return None
    return None


@dataclass
class Hooks:
    argv: Callable[[BenchEnv], list]
    origin_ready: Callable[[BenchEnv], bool]
    save_origin: Callable[[BenchEnv], int]
    parse_cpu: Callable[[str], Optional[float]]

    # Names a corpus may override, for diagnostics/guards.
    OVERRIDABLE = ('bench_argv', 'bench_origin_ready', 'bench_save_origin',
                   'bench_parse_cpu')


_HOOK_ATTRS = {
    'argv': 'bench_argv',
    'origin_ready': 'bench_origin_ready',
    'save_origin': 'bench_save_origin',
    'parse_cpu': 'bench_parse_cpu',
}

_MODULE_CACHE: dict = {}


def corpus_module(cfg: dict):
    """The module a corpus keeps its benchmark hooks in, or ``None``.

    The BENCHMARK script first, and the build script only as a fallback.

    Hooks used to be looked for only in ``build_script``, which tied a
    corpus's benchmark semantics to its builder — and the builders are being
    deleted (a corpus described by a private protocol needs no Python).  A
    deletion would have taken the hooks with it, silently: the harness falls
    back to its defaults, which for a corpus whose suite does not accept
    ``--baseline`` invokes it with one anyway.

    They were never builder code.  A hook receives a :class:`BenchEnv` the
    harness assembles — its own contract says "no corpus knowledge" — and the
    hooks in question read ``build_dir``, ``origin_dir`` and ``ok`` as
    PARAMETERS.  Nothing in them builds.

    The fallback stays because a corpus may legitimately keep both in one
    module, and because a config that declares only ``build_script`` (every
    unit test, most tooling) must keep working.
    """
    script = ((cfg or {}).get('benchmark_script')
              or (cfg or {}).get('build_script'))
    if not script:
        return None
    key = str(script)
    if key in _MODULE_CACHE:
        return _MODULE_CACHE[key]
    import sys
    path = cfg_mod.resolve_script(script, cfg or {})
    if not path.exists():
        _MODULE_CACHE[key] = None
        return None
    sys.path.insert(0, str(path.parent))
    try:
        mod = importlib.import_module(path.stem)
    except Exception:
        mod = None
    _MODULE_CACHE[key] = mod
    return mod


def resolve(cfg: dict) -> Hooks:
    """Defaults, with any same-named corpus hook overriding its slot."""
    mod = corpus_module(cfg)
    out = {}
    for slot, attr in _HOOK_ATTRS.items():
        fn = getattr(mod, attr, None) if mod is not None else None
        out[slot] = fn if callable(fn) else globals()[f'_default_{slot}']
    return Hooks(**out)


def overridden(cfg: dict) -> list:
    """Which hook slots this corpus overrides (diagnostics / guards)."""
    mod = corpus_module(cfg)
    if mod is None:
        return []
    return sorted(slot for slot, attr in _HOOK_ATTRS.items()
                  if callable(getattr(mod, attr, None)))
