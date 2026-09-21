"""Benchmark block: run the configured benchmark suite, parse counts,
manage the origin (generated golden) directory.
"""


import os
import shutil
import signal
import subprocess
import sys
import time

from pathlib import Path

from . import bench_hooks
from . import config as cfg_mod
from . import count
from . import log
from .log import Action
from .config import PROJECT_ROOT


def run_benchmark_suite(exe_path: Path, cfg: dict,
                        origin_dir: Path | None = None,
                        keep_going: bool = False,
                        timeout: int = 1800,
                        build_dir: Path | None = None) -> tuple[str, bool]:
    """Run the configured benchmark suite. Returns ``(output, ok)``.

    *origin_dir*, when given, is passed as ``--baseline`` so comparisons
    use the generated origin instead of the project's bundled goldens.

    ``timeout`` bounds the whole benchmark.py *process* (a hang guard).
    It must be generous: benchmark.py runs the suite serially (per-test
    timeouts like ``--timeout 10 --max-test-time 30 --retry 3`` are its
    own loop), so a tight process timeout (120s) kills a legitimate
    full-suite run mid-way (audit finding 7.2.1).

    The argv is built by the corpus's ``bench_argv`` hook, resolved from
    *cfg*; the harness supplies no corpus-specific flags of its own.  See
    :mod:`edd.bench_hooks` for the contract.
    """
    bscript = cfg_mod.benchmark_script_path(cfg or {})
    env = bench_hooks.BenchEnv(
        exe=exe_path, build_dir=build_dir, origin_dir=origin_dir,
        results_dir=None, timeout=timeout, keep_going=keep_going)
    cmd = [sys.executable, '-u', str(bscript)] + bench_hooks.resolve(cfg).argv(env)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, cwd=PROJECT_ROOT, start_new_session=True)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return (stdout or '') + '\n' + (stderr or ''), (proc.returncode == 0)
    except subprocess.TimeoutExpired:
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            proc.kill()
        stdout, stderr = proc.communicate()
        return (stdout or '') + '\n' + (stderr or ''), False


def parse_total_cpu(bench_output: str, cfg: dict | None = None) -> float | None:
    """Load-immune CPU seconds from the benchmark output, if it reports any.

    Delegates to the corpus's ``bench_parse_cpu`` hook (default: the
    ``Total CPU time: N.NNNs`` convention).  Returns None when nothing is
    reported, so callers fall back to wall elapsed.
    """
    return bench_hooks.resolve(cfg or {}).parse_cpu(bench_output)


def extract_fail_details(bench_output: str, bench_ok: bool) -> str:
    """Collect benchmark failure lines into a '; '-joined summary string."""
    fail_lines = [line.strip() for line in bench_output.splitlines()
                  if line.strip().startswith(('CRASHED', 'TIMEOUT', 'SLOW', 'FAIL '))]
    fail_details = '; '.join(fail_lines) if fail_lines else ''
    if not fail_lines and not bench_ok:
        fail_details = 'DIFF (unknown)'
    return fail_details


# ── Origin (generated golden) management ──────────────────────
# Both delegate to the corpus's hooks for the origin's own shape.  What an
# "origin" IS differs by corpus: a golden-file corpus stores reference
# outputs, a self-verifying corpus (one whose drivers check their own
# residuals and print a verdict) has no golden to store and records that the
# reference build ran green instead.  That is the corpus's decision to make,
# so it lives in the corpus's hooks — never in a branch here.
def builder_forget_build(builder, build_dir: Path) -> None:
    """Discard what a BUILD derived, keeping what the corpus SHIPS.

    The origin tree holds both, and they must not be confused: the sources,
    the third-party libraries under it and its resources are the AUTHORITY
    for every later state (nothing else can produce them), while the objects,
    the CMake build directory and the products are derived and will be made
    again.

    Asked of the builder rather than hard-coded here, because which
    subdirectories are derived is a fact about the corpus's layout — MYSTRAN
    builds into `_build/`, a make corpus into `mis/`, `mds/` and `bd/` —
    and a guess that removes too little leaves a stale build while one that
    removes too much destroys the authority.
    """
    forget = getattr(builder, '_forget_build', None)
    if forget is None:
        return
    forget(Path(build_dir))


def origin_ready(origin_dir: Path, cfg: dict | None = None) -> bool:
    """True if *origin_dir* already holds a usable origin for this corpus."""
    env = bench_hooks.BenchEnv(
        exe=Path(), build_dir=None, origin_dir=origin_dir,
        results_dir=None, timeout=0, keep_going=False)
    return bench_hooks.resolve(cfg or {}).origin_ready(env)


def save_origin(results_dir: Path, origin_dir: Path, cfg: dict | None = None,
                ok: bool = True) -> int:
    """Capture the origin from this run; returns the number of entries saved.

    A return of 0 means "nothing usable was captured" and the caller aborts —
    that is why a self-verifying corpus must record something explicit rather
    than vacuously copying nothing.
    """
    env = bench_hooks.BenchEnv(
        exe=Path(), build_dir=None, origin_dir=origin_dir,
        results_dir=results_dir, timeout=0, keep_going=False, ok=ok)
    return bench_hooks.resolve(cfg or {}).save_origin(env)


def origin_jobs(ctx) -> int:
    """Parallelism for the origin (pure-original) build: every logical core.

    Reading ``cfg['jobs'] or 1`` here instead pinned this build to **one**
    worker for every config that leaves the field null — the normal spelling,
    and what all three corpora ship — so a 6980-file LAPACK origin built one
    ``f951`` at a time on a 24-core box: ~6% CPU and tens of minutes.

    There is no longer anything to read: parallelism is a policy with no
    override, defined once in ``runner._resolve_jobs``.  ``ctx`` is kept as
    the parameter because every call site has one and this is the origin
    path's name for the answer.
    """
    from .runner import _resolve_jobs
    return _resolve_jobs(None)


def _publish_compile_commands(cfg: dict, build_dir: Path) -> None:
    """Copy the reference build's compile database to the path the config names.

    A corpus that needs per-file compiler flags gets them from a compile
    database, and for LAPACK that database is a BUILD ARTIFACT: CMake writes
    it next to the build it configured (``-DCMAKE_EXPORT_COMPILE_COMMANDS=ON``
    in the corpus's own CMake configure).  For the reference build that
    directory is the scratch ``_origin_<mode>_tmp`` — not the path a consumer
    reads — so without this the file the config declares is never created on a
    clean tree, and the run dies at startup before its first step.

    Best-effort by design: a corpus that exports nothing (MYSTRAN, NASTRAN-95
    — neither passes the export flag) is a no-op, and an absent database is
    reported by whoever RESOLVES the plan, where the failure has a cause to
    name.  An existing target is left alone: rewriting it would move its mtime
    and could force a needless downstream reconciliation.
    """
    declared = (cfg or {}).get('compile_commands')
    if not declared:
        return  # this corpus does not use a database
    produced = Path(build_dir) / 'compile_commands.json'
    target = Path(declared)
    if target.exists() or not produced.exists():
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(produced, target)
    except OSError as exc:
        log.action(f"compile database publish failed: {exc}",
                   action=Action.WARN)


def ensure_origin(ctx, mode: str = 'debug', timeout: int = 1800) -> bool:
    """Make sure ``$BUILD_DIR/origin_<mode>/`` exists before the EDD loop runs.

    Generated by building the ORIGINAL (un-replaced) project and running the
    full suite on it — NOT by using the project's bundled goldens.  Reused
    as-is when already present.  Returns True when ready.
    """
    origin_dir = Path(ctx.origin_dir)
    # The reference build's CMake dir IS the origin dir.  It used to be a
    # sibling scratch (`_origin_<mode>_tmp`) that the build wrote and the
    # benchmark then published from, and the split cost more than it bought:
    #   * the onboard skill captures a corpus's protocol from an ALREADY-BUILT
    #     tree, and the protocol's paths (a relative `-I`, a third-party
    #     header, a bundled library) point into THAT tree.  A flow that builds
    #     somewhere else leaves them pointing at a tree it no longer
    #     maintains — and the cure is not to rewrite the paths but for both
    #     to name the same directory;
    #   * a purged `build_<corpus>` can be rebuilt, and the rebuild lands
    #     where the protocol expects because there is only one place it could.
    # So there is ONE origin tree: the build happens IN it, and the reference
    # `.out` files stay in it too, exactly as before — the only thing that
    # changed is WHERE THE BUILD WROTE, which was the whole point.
    build_dir = origin_dir
    if origin_ready(origin_dir, ctx.cfg):
        log.action(f"origin {origin_dir} already exists — using directly",
                   action=Action.INFO)
        # An already-good origin can still be missing the PUBLISHED database
        # (the file is what gets deleted, not the build tree), so publish on
        # this path too rather than only after a build.
        _publish_compile_commands(ctx.cfg, build_dir)
        return True

    build_dir = Path(build_dir).resolve()
    log.action("origin missing — generating from original build ...",
               action=Action.INFO)
    builder = ctx.builder
    fflags, _cxxflags = builder._get_flags(mode)
    jobs = origin_jobs(ctx)
    # NOT `rmtree(build_dir)`: the build dir IS the origin tree, and the
    # origin tree is an AUTHORITY — it holds the corpus's sources, its
    # third-party libraries and its resources, which nothing can regenerate.
    # Only what a build DERIVES may be discarded, and the builder knows which
    # that is (see `builder_forget_build`): `_build/`, `bin/`, the objects.
    builder_forget_build(builder, build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    builder._setup_build_dir(build_dir, cpp_candidates_dir=None)
    ok, build_output = builder._build_fort(build_dir, jobs, fflags, clean=True)
    if not ok:
        log.action("origin build failed — cannot run EDD loop",
                   action=Action.ERROR)
        return False
    # Same two screen lines as build_and_bench: phase timing from the log
    # system's natural +seconds stamp, benchmark wall time explicit.
    log.action(f"build OK — {build_dir.name}",
               action=Action.OK)
    exe_path = build_dir / 'bin' / builder.BINARY_NAME
    # The origin dir IS the --baseline this run is generating.  benchmark.py
    # hard-errors (exit 1) on a missing baseline dir, so it must exist (as an
    # empty dir) BEFORE the suite runs — otherwise every test errors out, no
    # .out is captured, and origin comes out empty.  With an empty baseline
    # every test has output_golden=None → runtime-only PASS → .out saved.
    origin_dir.mkdir(parents=True, exist_ok=True)
    # Run the FULL suite on the original.  No golden is compared; -k keeps
    # going so every test's .out is captured.
    _bench_t0 = time.monotonic()
    bench_output, bench_ok = run_benchmark_suite(
        exe_path, timeout=timeout, cfg=ctx.cfg,
        origin_dir=origin_dir, keep_going=True, build_dir=build_dir)
    _cpu = parse_total_cpu(bench_output, ctx.cfg)
    _ts = _cpu if _cpu is not None else time.monotonic() - _bench_t0
    log.action(f"benchmark OK — {_ts:.3f}s"
               + (" (cpu)" if _cpu is not None else " (wall)"),
               action=Action.OK)
    bc = count.BenchCounts.parse(bench_output)
    if bc.crash > 0 or bc.timeout > 0:
        log.action(f"origin run failed "
                   f"({bc.crash} crash, {bc.timeout} timeout) — cannot proceed",
                   action=Action.ERROR)
        return False
    n = save_origin(build_dir / 'benchmark_results', origin_dir,
                    ctx.cfg, ok=bench_ok)
    if n == 0:
        log.action(f"origin run captured nothing "
                   f"(bench_ok={bench_ok}, {n} entries) — aborting; "
                   f"see {build_dir / 'benchmark_results'}",
                   action=Action.ERROR)
        return False
    # Keep the origin EXECUTABLE with the baseline: the _origin_*_tmp dir
    # is a scratch area rmtree'd on regeneration, but the pure-Fortran
    # reference binary is what regression/perf tooling compares against
    # (baseline timing, mixed-vs-pure syscall profiles).  Only a corpus
    # whose run target IS an executable has one to copy.
    exe_dst = None
    if exe_path.is_file():
        try:
            exe_dst = origin_dir / 'bin' / builder.BINARY_NAME
            exe_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(exe_path, exe_dst)
        except OSError as exc:
            log.action(f"origin exe copy failed: {exc}", action=Action.WARN)
    log.action(f"origin generated: {origin_dir} ({n} entries, "
               f"exe {exe_dst})", action=Action.INFO)
    # The reference build is what PRODUCES the compile database the config
    # declares (CMake exports it into this build dir).  Publish it now, so the
    # plan can be resolved after this step — see edd_mods.edd_resolve_plan.
    _publish_compile_commands(ctx.cfg, build_dir)
    return True
