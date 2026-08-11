"""Build block: mixed Fortran/C++ build + benchmark orchestration.

Wraps the project's build script (builder module) — the contract is
identical to v1: PASS+WIP stems compile from .cpp, everything else from .f.
"""


import time
from pathlib import Path

from . import bench
from . import log


def build_and_bench(ctx, clean: bool = False) -> tuple[bool, str, str, float]:
    """Build the current mixed tree and run the benchmark suite.

    Returns ``(ok, output, fail_details, bench_elapsed)``.

    *ctx.stem_status* is the FULL state dict — PASS+WIP use .cpp,
    everything else uses .f.  *clean* forces a from-scratch build
    (required by bisect so each batch is isolated from stale .o).
    """
    builder = ctx.builder
    state = {'stem_status': ctx.stem_status}

    ok, build_output = builder._build_mixed(
        ctx.build_curr, state, ctx.args.jobs, ctx.fflags, ctx.cxxflags,
        clean=clean, incremental=(not clean) and ctx.incr,
        cpp_candidates_dir=ctx.cpp_candidates)
    if not ok:
        return False, build_output, '', 0.0

    exe_path = ctx.build_curr / 'bin' / builder.BINARY_NAME
    bench_start = time.monotonic()
    bench_output, bench_ok = bench.run_benchmark_suite(
        exe_path, cfg=ctx.cfg, origin_dir=ctx.origin_dir)
    bench_elapsed = time.monotonic() - bench_start
    build_output += '\n' + bench_output

    fail_details = bench.extract_fail_details(bench_output, bench_ok)
    return True, build_output, fail_details, bench_elapsed


def write_stem_log(ctx, key: str, output: str) -> Path:
    """Write the build+bench output for *key* to f2c_log/<sub>/<stem>.log."""
    subdir, fname = key.split('/', 1)
    log_path = ctx.log_dir / subdir / f'{Path(fname).stem}.log'
    log.write_log(log_path, output)
    return log_path
