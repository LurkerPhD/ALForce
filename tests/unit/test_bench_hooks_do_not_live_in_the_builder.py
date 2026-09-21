"""A corpus's benchmark hooks are not a builder's job.

The three per-corpus builder modules are being deleted; each also happens to
host its corpus's benchmark hooks (`bench_argv`, `bench_origin_ready`,
`bench_save_origin`), because the harness looks for them in the module
``build_script`` names.  So deleting a builder would silently take the
corpus's benchmark semantics with it — and the failure is quiet: the hooks
fall back to the harness defaults, which for a corpus whose suite does not
take a ``--baseline`` produces a run that looks fine and measures the wrong
thing.

They are not builder code.  A hook receives a `BenchEnv` the HARNESS
assembles — its contract says "no corpus knowledge" — and the three hooks in
question only read `build_dir`, `origin_dir` and `ok` as parameters.  Nothing
in them builds.  So they belong to the corpus's BENCHMARK, and the harness
has to look there.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture()
def cfg(tmp_path: Path) -> dict:
    """A corpus's benchmark script, which owns its hooks.

    The fixture also plants a ``build_script`` module with a conflicting
    hook, as a decoy: the builders are deleted and the harness must not look
    there, so a hook found in one would be a leftover looking live.
    """
    (tmp_path / 'bench_mod.py').write_text(
        'def bench_argv(env):\n'
        "    return ['-x', str(env.build_dir)]\n"
        '\n'
        'def bench_origin_ready(env):\n'
        "    return (env.origin_dir / 'stamp').is_file()\n")
    (tmp_path / 'build_mod.py').write_text(
        'def bench_argv(env):\n'
        "    return ['-x', 'FROM-THE-BUILDER']\n")
    return {'_config_dir': tmp_path,
            'benchmark_script': str(tmp_path / 'bench_mod.py'),
            'build_script': str(tmp_path / 'build_mod.py')}


def test_a_hook_is_found_in_the_benchmark_module(cfg):
    """The corpus's benchmark owns its benchmark hooks."""
    from scripts_v2.edd import bench_hooks
    h = bench_hooks.resolve(cfg)
    env = bench_hooks.BenchEnv(exe=Path('/x'), build_dir=Path('/tree'),
                               origin_dir=Path('/base'), results_dir=None,
                               timeout=1, keep_going=False)
    assert h.argv(env) == ['-x', '/tree'], (
        'the benchmark module\'s hook was not reached, so the corpus\'s own '
        'benchmark semantics would be lost the moment its builder is deleted')


def test_the_benchmark_module_wins_over_the_build_module(cfg):
    """Both declare one, and the benchmark's is the right answer.

    Pinned because "whichever loaded first" is how two sources become a
    coin flip.
    """
    from scripts_v2.edd import bench_hooks
    h = bench_hooks.resolve(cfg)
    env = bench_hooks.BenchEnv(exe=Path('/x'), build_dir=Path('/tree'),
                               origin_dir=Path('/base'), results_dir=None,
                               timeout=1, keep_going=False)
    assert 'FROM-THE-BUILDER' not in h.argv(env)


def test_a_corpus_with_no_benchmark_module_keeps_the_defaults(tmp_path):
    """Tolerant, like the build script: minimal configs still run."""
    from scripts_v2.edd import bench_hooks
    h = bench_hooks.resolve({'_config_dir': tmp_path})
    env = bench_hooks.BenchEnv(exe=Path('/x'), build_dir=None,
                               origin_dir=Path('/base'), results_dir=None,
                               timeout=7, keep_going=True)
    assert h.argv(env) == ['-x', '/x', '--timeout', '7', '--baseline',
                           '/base', '-k']


def test_no_corpus_keeps_a_hook_ONLY_in_its_builder():
    """The point of the move: deleting a builder must not lose a hook.

    Asserted over the shipped configs, because the loss is silent — the
    harness falls back to its defaults, and a default that disagrees with the
    corpus invokes its suite wrongly while looking fine.

    Not "every corpus declares hooks": a corpus whose benchmark takes exactly
    the conventional argv NEEDS none, and MYSTRAN is that case.  What is
    forbidden is a hook that exists in the build script and NOT in the
    benchmark script — because that is the one a deletion would take away.
    """
    configs = sorted(REPO.glob('f2c_*.json'))
    assert configs, 'no corpus configs'
    offenders = []
    for c in configs:
        cfg = json.loads(c.read_text(encoding='utf-8'))
        build_mod, bench_mod = cfg.get('build_script'), cfg.get('benchmark_script')
        if not build_mod:
            continue
        bp = Path(build_mod)
        if not bp.is_absolute():
            bp = REPO / bp
        if not bp.is_file():
            continue
        btext = bp.read_text(encoding='utf-8')
        declared = [n for n in ('bench_argv', 'bench_origin_ready',
                                'bench_save_origin')
                    if f'def {n}' in btext]
        if not declared:
            continue                    # uses the defaults; nothing to lose
        bntext = ''
        if bench_mod:
            bnp = Path(bench_mod)
            if not bnp.is_absolute():
                bnp = REPO / bnp
            if bnp.is_file():
                bntext = bnp.read_text(encoding='utf-8')
        still_here = [n for n in declared if f'def {n}' in bntext]
        missing = sorted(set(declared) - set(still_here))
        if missing:
            offenders.append(f'{c.name}: {bp.name} still hosts {missing}')
    assert offenders == [], offenders
