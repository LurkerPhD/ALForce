"""A self-verifying corpus's benchmark hooks live in its BENCHMARK script.

Each corpus's suite has its own conventions, and the harness must not know
them: `edd/bench_hooks.py` assembles a `BenchEnv` and looks for
`bench_argv` / `bench_origin_ready` / `bench_save_origin` in the module named
by the corpus's `benchmark_script`.  A corpus that declares none gets the
convention default — a single executable, a `--baseline` directory and `-k`.

LAPACK is SELF-VERIFYING and needs three of those four slots: each driver
computes its own residuals, so there is no golden file to point `--baseline`
at, and the run target is the built tree rather than one binary.  Its hooks
lived in `lapack-build/scripts/build_lapack.py` until the three per-corpus
builders were deleted, and did not move with them — silently, because a
missing hook is not an error, it is a fallback.  Measured: LAPACK's build
came back green (7045/7045 objects linked) and the benchmark died at argument
parsing with

    benchmark_lapack.py: error: unrecognized arguments: --baseline ... -k

which names the benchmark script rather than the deleted hook.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAPACK = ROOT / '.github' / 'skills' / 'lapack-benchmark' / 'scripts' \
    / 'benchmark_lapack.py'


def _cfg(name: str) -> dict:
    cfg = json.loads((ROOT / name).read_text())
    cfg['_config_dir'] = ROOT
    return cfg


def test_the_harness_reads_the_corpus_benchmark_script(tmp_path):
    """The mechanism the hooks depend on: they are looked up THERE."""
    from scripts_v2.edd import bench_hooks
    cfg = _cfg('f2c_lapack.json')
    mod = bench_hooks.corpus_module(cfg)
    assert mod is not None, 'the corpus benchmark script did not import'
    assert mod.__file__ == str(LAPACK)


def test_lapack_overrides_the_three_slots_it_needs():
    """Default, `origin_ready`, `save_origin` are all corpus-specific here."""
    from scripts_v2.edd import bench_hooks
    hooks = bench_hooks.resolve(_cfg('f2c_lapack.json'))
    defaults = bench_hooks.resolve({})
    for slot in ('argv', 'origin_ready', 'save_origin'):
        assert getattr(hooks, slot) is not getattr(defaults, slot), (
            f'{slot} fell back to the convention default; a self-verifying '
            f'corpus does not have a golden file to point --baseline at')


def test_the_argv_points_at_the_TREE_and_passes_no_baseline():
    """The two flags the default adds that this suite does not accept."""
    from scripts_v2.edd import bench_hooks
    hooks = bench_hooks.resolve(_cfg('f2c_lapack.json'))
    env = bench_hooks.BenchEnv(
        exe=Path('/tmp/build/bin/x'), build_dir=Path('/tmp/build'),
        origin_dir=Path('/tmp/origin'), results_dir=None,
        timeout=1800, keep_going=True)
    argv = hooks.argv(env)

    assert argv == ['-x', '/tmp/build']
    assert '--baseline' not in argv, (
        'a self-verifying corpus has no golden to compare against')
    assert '-k' not in argv
    assert str(env.timeout) not in argv, (
        'the process bound must not become the per-test bound')


def test_the_benchmark_script_still_accepts_what_the_hook_builds():
    """The hook and the script's parser are two files that must agree."""
    import subprocess
    import sys
    r = subprocess.run([sys.executable, str(LAPACK), '-x', '/tmp/nope'],
                       capture_output=True, text=True, timeout=60)
    assert 'unrecognized arguments' not in r.stderr, r.stderr
