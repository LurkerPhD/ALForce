"""Build block: mixed Fortran/C++ build + benchmark orchestration.

Wraps the project's build script (builder module) — the contract is
identical to v1: PASS+WIP stems compile from .cpp, everything else from .f.
"""


import hashlib
import time
from pathlib import Path

from alcorpora.verify import reference as bench
from alcorpora.verify import log
from alcorpora.verify.log import Action
from . import reconcile


def _binary_hash(exe_path: Path) -> str:
    """SHA-256 (first 12 hex chars) of the built binary — identical format
    to the NASTRAN-95 ``_write_build_tag`` screen line, so every flow that
    funnels through ``build_and_bench`` (edd_loop, find_bad_apples) prints
    the same build identity a user can grep across runs."""
    if not exe_path.exists():
        return "no-binary"
    h = hashlib.sha256()
    with exe_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def _purge_stale_module_files(ctx) -> None:
    """Remove stale Fortran ``.mod`` files for C++-mode module producers.

    Fortran consumers resolve ``USE`` through a compiler-generated module file.
    When a MODULE producer is converted to C++, no valid ``.mod`` may remain:
    a stale file from an earlier Fortran build would let a still-Fortran
    consumer compile (and make ``find_bad_apples`` report a false clean).

    The module output locations are project-specific, so the project config
    declares them in ``module_dirs`` relative to ``ctx.build_curr``.
    """
    deps = getattr(ctx, 'deps', None)
    if deps is None:
        return

    module_names = set()
    for key in ctx.pass_wip_set():
        module_names.update(deps.module_defs.get(key, ()))
    if not module_names:
        return

    purged = 0
    for rel_dir in getattr(ctx, 'module_dirs', []):
        mod_dir = ctx.build_curr / rel_dir
        if not mod_dir.is_dir():
            continue
        for mod_path in mod_dir.glob('*.mod'):
            if mod_path.stem.lower() in module_names:
                mod_path.unlink()
                purged += 1
    if purged:
        log.action(f"purged {purged} stale module file(s)",
                   action=Action.WARN)


def build_and_bench(ctx, clean: bool = False, prev_converted=None,
                    incremental_override=None,
                    keep_going: bool = True) -> tuple[bool, str, str, float]:
    """Build the current mixed tree and run the benchmark suite.

    Returns ``(ok, output, fail_details, bench_elapsed)``.

    *ctx.stem_status* is the FULL state dict — PASS+WIP use .cpp,
    everything else uses .f.  *clean* forces a from-scratch build.

    *prev_converted*: the previous iteration's PASS+WIP stem set, enabling
    incremental object cleanup (find_bad_apples).  With ``clean=False`` and
    *prev_converted* given, only .o whose compilation mode changed are
    deleted; make reuses every unchanged object.  *incremental_override*
    forces the WIP-only incremental mode regardless of ``ctx.incr``.
    """
    # Every C++-involving build consumes cpp_candidates output.  All flows
    # (edd_loop, find_bad_apples) funnel through this single choke point,
    # so the staleness check lives here instead of each flow remembering to
    # call reconcile: ensure_current purges + reconverts when src/ .py is
    # newer than cpp_candidates (and converts when it is missing), before
    # make ever reads a stale .cpp.  No-op when the output is fresh.
    reconcile.ensure_current(ctx)

    builder = ctx.builder
    state = {'stem_status': ctx.stem_status}

    _purge_stale_module_files(ctx)

    incremental = (not clean) and (
        incremental_override if incremental_override is not None else ctx.incr)
    ok, build_output = builder._build_mixed(
        ctx.build_curr, state, ctx.args.jobs, ctx.fflags, ctx.cxxflags,
        clean=clean, incremental=incremental,
        cpp_candidates_dir=ctx.cpp_candidates,
        prev_converted=prev_converted)
    if not ok:
        return False, build_output, '', 0.0
    # Two screen lines with natural timing (the log system stamps each
    # action with +seconds since the last): build done, then benchmark done
    # — wall time of each phase is readable without synthesizing it.
    log.action(f"build OK — {ctx.build_curr.name}",
               action=Action.OK)

    exe_path = ctx.build_curr / 'bin' / builder.BINARY_NAME
    # Build identity on every build, same format as the NASTRAN-95
    # ``_write_build_tag`` line (hash=<sha256[:12]>...) so find_bad_apples
    # and edd_loop report the binary they just produced (grep-able across
    # batch logs).  Unlike ``_write_build_tag`` this prints unconditionally
    # — a batch build that leaves the binary byte-identical still tells the
    # operator which build is in play.
    log.action(f"build hash: {_binary_hash(exe_path)}",
               action=Action.INFO)
    # ``exe_path`` above is the convention a ONE-PRODUCT corpus follows
    # (``<tree>/bin/<name>``) and it is used for the build IDENTITY only —
    # never handed to the plan as the target.  The plan resolves its own
    # target from what it declares: a ``product`` corpus names the
    # directories its product may sit in (``<tree>/source/mds``,
    # ``<tree>/Binaries`` — spellings the ``bin/`` convention does not know),
    # and a ``tree`` corpus is judged where its registrations live.  Passing
    # the convention as an override replaced that answer with a guess:
    # measured on Reference-LAPACK, whose plan says ``target.kind: tree`` and
    # resolves to ``<tree>/build`` while the harness ran ``ctest`` in
    # ``<tree>/bin/lapack`` and died on FileNotFoundError.  An explicit
    # override remains the CLI's ``--exe``; this flow does not have one.
    bench_start = time.monotonic()
    bench_output, bench_ok = bench.run_benchmark_suite(
        None, cfg=ctx.cfg, origin_dir=ctx.origin_dir,
        keep_going=keep_going, build_dir=ctx.build_curr)
    bench_elapsed = time.monotonic() - bench_start
    build_output += '\n' + bench_output
    fail_details = bench.extract_fail_details(bench_output, bench_ok)
    # Screen line must reflect the real outcome, not just "the suite ran":
    # a DIFF/CRASH/TIMEOUT failure still returns a clean process exit, so a
    # bare ``benchmark OK`` read as PASS while the batch was judged bad a
    # line later (observed: single-stem MITC4 batch printed OK then
    # ``confirmed bad (DIFF)``).  Label FAIL with the failure summary.
    #
    # Report the LOAD-IMMUNE CPU time (sum of per-deck child CPU) that the
    # benchmark runner provides — the number the regression gate compares for
    # C++-vs-Fortran parity — falling back to wall elapsed.  Wall is
    # contaminated by competing load and frequency scaling.
    bench_cpu = bench.parse_total_cpu(bench_output, ctx.cfg)
    time_s = bench_cpu if bench_cpu is not None else bench_elapsed
    suffix = ' (cpu)' if bench_cpu is not None else ' (wall)'
    if bench_ok and not fail_details:
        log.action(f"benchmark OK — {time_s:.3f}s{suffix}",
                   action=Action.OK)
    else:
        log.action(f"benchmark FAIL — {time_s:.3f}s{suffix}"
                   f" ({fail_details or 'DIFF (unknown)'})",
                   action=Action.FAIL)

    return True, build_output, fail_details, bench_elapsed


def write_stem_log(ctx, key: str, output: str) -> Path:
    """Write the build+bench output for *key* to f2c_log/<sub>/<stem>.log."""
    subdir, fname = key.split('/', 1)
    log_path = ctx.log_dir / subdir / f'{Path(fname).stem}.log'
    log.write_log(log_path, output)
    return log_path
