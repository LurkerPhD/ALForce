#!/usr/bin/env python3
"""scripts_v2/manual_sweep.py — manual full-C++ build + benchmark driver.

Same build path as ``full_cpp_sweep.py`` (reconcile staleness → reconvert →
``_build_mixed``) but WITHOUT the agent-driven fix flow, so the caller
(a human or this agent) can triage failures manually.

Usage:
  python3 scripts_v2/manual_sweep.py [--build-only] [-m debug|release] [-j N]
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / 'util'))

import scripts_v2  # noqa: E402,F401  (bootstraps the ALCorpora submodule path)
from alcorpora.verify import reference as bench, log  # noqa: E402
from edd import config, events, state as st  # noqa: E402
from alcorpora.verify.log import Action  # noqa: E402
from edd.context import EddContext  # noqa: E402
from full_cpp_sweep import _build_all_cpp  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', '-c', default='f2c_nastran95.json')
    ap.add_argument('--mode', '-m', choices=['debug', 'release'], default='debug')
    ap.add_argument('--build-only', action='store_true',
                    help='Build only; do not run the benchmark suite')
    ap.add_argument('--bench-timeout', type=int, default=3600,
                    help='Wall-clock budget for the whole benchmark suite')
    args = ap.parse_args()

    cfg = config.load_config(config.resolve_corpus_config_path(args.config))
    # All logical cores, always: parallelism is a policy with no override
    # (see runner._resolve_jobs).  The old flag defaulted to 16, silently
    # leaving a third of a 24-core box idle even when nobody passed it.
    from edd import runner
    args.jobs = runner._resolve_jobs(None)

    log_path = Path(cfg['target_dir']) / 'manual_sweep.log'
    events.rotate_log(log_path)
    log.install_tee(log_path)
    log.reset_ts()
    ctx = EddContext(cfg, args)

    stem_status = st.load_state(ctx.state_path)
    if not stem_status:
        log.action("no stems in f2c_state.json", action=Action.ERROR)
        return 1
    ctx.stem_status = dict(stem_status)

    ok, output = _build_all_cpp(ctx, ctx.stem_status)
    sys.stdout.write(output[-6000:] if len(output) > 6000 else output)
    if not ok:
        log.action("BUILD FAILED", action=Action.ERROR)
        return 1
    log.action("BUILD OK", action=Action.OK)

    if args.build_only:
        return 0

    # The plan resolves its own target (see edd_mods.bl_build_bench); the
    # `<tree>/bin/<binary_name>` convention is a guess that is wrong for a
    # library and for a tree corpus.
    bench_output, bench_ok = bench.run_benchmark_suite(
        None, cfg=ctx.cfg, origin_dir=ctx.origin_dir,
        timeout=args.bench_timeout, build_dir=ctx.build_curr)
    sys.stdout.write(bench_output)
    if bench_ok:
        log.action("BENCH OK", action=Action.OK)
        return 0
    log.action("BENCH FAIL", action=Action.ERROR)
    return 1


if __name__ == '__main__':
    sys.exit(main())
