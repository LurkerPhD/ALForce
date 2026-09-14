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

from . import config as cfg_mod
from . import count
from . import log
from .log import Action
from .config import PROJECT_ROOT


def run_benchmark_suite(exe_path: Path, cfg: dict,
                        origin_dir: Path | None = None,
                        keep_going: bool = False,
                        timeout: int = 1800) -> tuple[str, bool]:
    """Run the configured benchmark suite. Returns ``(output, ok)``.

    *origin_dir*, when given, is passed as ``--baseline`` so comparisons
    use the generated origin instead of the project's bundled goldens.

    ``timeout`` bounds the whole benchmark.py *process* (a hang guard).
    It must be generous: benchmark.py runs the suite serially (per-test
    timeouts like ``--timeout 10 --max-test-time 30 --retry 3`` are its
    own loop), so a tight process timeout (120s) kills a legitimate
    full-suite run mid-way (audit finding 7.2.1).
    """
    bscript = cfg_mod.benchmark_script_path(cfg or {})
    cmd = [sys.executable, '-u', str(bscript), '-x', str(exe_path),
           '--timeout', '10']
    if origin_dir is not None:
        cmd += ['--baseline', str(origin_dir)]
    if keep_going:
        cmd += ['-k']
    if 'nastran95' in str(bscript):
        cmd += ['--max-test-time', '30', '--retry', '3']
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


def parse_total_cpu(bench_output: str) -> float | None:
    """Parse the ``Total CPU time: N.NNNs`` line benchmark.py now prints.

    This is the load-immune deck-compute aggregate (sum of each deck's child
    CPU user+sys), the value the regression gate compares for C++-vs-Fortran
    parity.  Returns None when the line is absent (older benchmark.py /
    non-nastran suite), so callers fall back to wall elapsed.
    """
    for line in bench_output.splitlines():
        # NASTRAN benchmark.py prints "Total CPU time:"; the MYSTRAN
        # benchmark prints "Benchmark Total CPU time:" (the bare "Total CPU
        # time =" is MYSTRAN's OWN per-run output line, filtered from .f06).
        if 'Total CPU time' in line and 'Benchmark Total' not in line \
                and not line.strip().startswith('Total CPU time ='):
            try:
                return float(line.split(':')[1].strip().rstrip('s'))
            except (IndexError, ValueError):
                return None
        if 'Benchmark Total CPU time' in line:
            try:
                return float(line.split(':')[1].strip().rstrip('s'))
            except (IndexError, ValueError):
                return None
    return None


def extract_fail_details(bench_output: str, bench_ok: bool) -> str:
    """Collect benchmark failure lines into a '; '-joined summary string."""
    fail_lines = [line.strip() for line in bench_output.splitlines()
                  if line.strip().startswith(('CRASHED', 'TIMEOUT', 'SLOW', 'FAIL '))]
    fail_details = '; '.join(fail_lines) if fail_lines else ''
    if not fail_lines and not bench_ok:
        fail_details = 'DIFF (unknown)'
    return fail_details


# ── Origin (generated golden) management ──────────────────────
def origin_ready(origin_dir: Path) -> bool:
    """True if *origin_dir* already holds generated golden .out files."""
    return bool(origin_dir.exists()) and any(origin_dir.rglob('*.out'))


def save_origin(results_dir: Path, origin_dir: Path) -> int:
    """Copy generated .out files from *results_dir* to *origin_dir*.

    Layout: ``<name>/<stem>.out`` (same layout the benchmark expects from
    ``--baseline``).  Returns the number of files copied.
    """
    if not results_dir.exists():
        return 0
    n = 0
    for out in results_dir.rglob('*.out'):
        if out.name == 'golden.out':
            continue  # benchmark helper symlink — not a test output
        rel = out.relative_to(results_dir)
        dst = origin_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(out), str(dst))
        n += 1
    return n


def origin_jobs(ctx) -> int:
    """Parallelism for the origin (pure-original) build.

    The entry points (``edd_loop`` / ``find_bad_apples``) already resolve
    ``--jobs``: the CLI default is every logical core, and a config ``jobs``
    value overrides it.  Reading ``cfg['jobs']`` directly here instead
    returned 1 for every config that leaves it null — which is the normal
    spelling, and what ``f2c_lapack.json`` and ``f2c_nastran95.json`` both
    ship — so the origin build ran single-threaded on a 24-core box: one
    ``f951`` at a time, ~6% CPU, tens of minutes per project.

    ``ctx.args`` is the already-resolved value; ``cfg`` is the fallback for
    callers that build a context without going through those entry points.
    The None ⇒ all-cores rule itself lives in ``runner._resolve_jobs``.
    """
    from .runner import _resolve_jobs
    jobs = getattr(ctx.args, 'jobs', None)
    if jobs is None:
        jobs = ctx.cfg.get('jobs')
    return _resolve_jobs(jobs)


def ensure_origin(ctx, mode: str = 'debug', timeout: int = 1800) -> bool:
    """Make sure ``$BUILD_DIR/origin_<mode>/`` exists before the EDD loop runs.

    Generated by building the ORIGINAL (un-replaced) project and running the
    full suite on it — NOT by using the project's bundled goldens.  Reused
    as-is when already present.  Returns True when ready.
    """
    origin_dir = ctx.origin_dir
    if origin_ready(origin_dir):
        log.action(f"origin {origin_dir} already exists — using directly",
                   action=Action.INFO)
        return True

    origin_dir = Path(origin_dir).resolve()
    log.action("origin missing — generating from original build ...",
               action=Action.INFO)
    builder = ctx.builder
    fflags, _cxxflags = builder._get_flags(mode)
    jobs = origin_jobs(ctx)
    build_dir = origin_dir.parent / f'_origin_{mode}_tmp'
    if build_dir.exists():
        shutil.rmtree(build_dir)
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
        origin_dir=origin_dir, keep_going=True)
    _cpu = parse_total_cpu(bench_output)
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
    n = save_origin(build_dir / 'benchmark_results', origin_dir)
    if n == 0:
        log.action(f"origin run produced no .out files "
                   f"(bench_ok={bench_ok}, {n} captured) — aborting; "
                   f"see {build_dir / 'benchmark_results'}",
                   action=Action.ERROR)
        return False
    # Keep the origin EXECUTABLE with the baseline: the _origin_*_tmp dir
    # is a scratch area rmtree'd on regeneration, but the pure-Fortran
    # reference binary is what regression/perf tooling compares against
    # (baseline timing, mixed-vs-pure syscall profiles).
    try:
        exe_dst = origin_dir / 'bin' / builder.BINARY_NAME
        exe_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(exe_path, exe_dst)
    except OSError as exc:
        log.action(f"origin exe copy failed: {exc}", action=Action.WARN)
    log.action(f"origin generated: {origin_dir} ({n} .out files, "
               f"exe {exe_dst})", action=Action.INFO)
    return True
