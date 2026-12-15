#!/usr/bin/env python3
"""scripts_v2/full_cpp_sweep.py — full-C++ build sweep.

Force every stem to C++ (all PASS), build the whole tree, and repair
compile errors one root cause at a time.  Each build failure is triaged
by the error-to-test baseline agent (extracts a minimal gap test, commits
it, then tdd_loop processes open todo entries), after which the sweep rebuilds.
Loops until the pure-C++ build succeeds.  There is NO iteration budget
unless the caller passes one (the standalone CLI's ``--max-iterations``);
a round that leaves the build failing with the SAME error signature as the
previous one made no progress and ends the sweep, which is what keeps an
unfixable compile error from spinning here forever.

By default only COMPILE failures are fixed.  With ``--benchmark`` the
sweep also runs the benchmark suite after a successful build; a non-PASS
benchmark (DIFF/TIMEOUT/CRASHED) is treated like a build failure and
enters the same fix flow (this is how the old edd baseline auto-fix
behaved when the mixed build compiled but the numbers drifted).

The loop itself is :func:`sweep_all_cpp_to_build`, a plain callable: the
CLI (``main``) is a thin wrapper over it, and it is also the BUILD_FAIL
PHASE of the edd/find_bad_apples fix flow (``edd_mods.
edd_fix_build_failures``), which runs it between the conversion-failure
phase and the per-stem/runtime phase.  There is exactly one
implementation of the loop.  The embedded phase passes no budget — it runs
until the tree builds — so it can never return SWEEP_EXHAUSTED; what ends
it early is the fix flow aborting (SWEEP_GIVEUP) or a round that changed
nothing (SWEEP_NO_PROGRESS), and both are handed on to the per-stem phase.

Usage:
  python3 scripts_v2/full_cpp_sweep.py [-c CONFIG] [--all-pass]
      [--build-dir DIR] [--benchmark] [--max-iterations N] [--agent P]
      [-j N] [-m debug|release]

--all-pass temporarily sets every stem to PASS in f2c_state.json (the
  original state is backed up to <target>/f2c_state.sweep_backup.json;
  restore it afterwards or let edd_loop --reset regenerate).  The CLI
  leaves the table as it ends; the embedded phase asks for
  ``restore_state=True`` instead, so the flow that called it gets its own
  conversion state back rather than the all-PASS table.  Each round first
  deletes that backup and the round's own baseline.log, so a round never
  inherits the previous one's residue.
"""


import argparse
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts_v2' / 'util'))

from agent_runner import list_agent_names  # noqa: E402

import scripts_v2  # noqa: E402,F401  (bootstraps the ALCorpora submodule path)
from alcorpora.verify import reference as bench, counts as count, log  # noqa: E402
from edd import config, events, reconcile, state as st  # noqa: E402
from alcorpora.verify.log import Action  # noqa: E402
from edd.context import EddContext  # noqa: E402
from edd.mod import (ABORT, AGENT_FAILED, AGENT_EXIT_CODE, PAUSED,  # noqa: E402
                     PAUSE_EXIT_CODE, run_flow)
from edd.modules import error_to_test_mods  # noqa: E402, F401 (registers fix_flow modules)

BACKUP_SUFFIX = 'f2c_state.sweep_backup.json'

# sweep verdicts returned by :func:`sweep_all_cpp_to_build`.  The CLI maps
# SWEEP_PASS to exit 0 and every other verdict to exit 1 (unchanged).
SWEEP_PASS = 'pass'            # the whole tree built (and benchmarked) as C++
SWEEP_GIVEUP = 'giveup'        # the fix flow aborted
SWEEP_EXHAUSTED = 'exhausted'  # the caller's iteration budget ran out
SWEEP_NO_PROGRESS = 'no_progress'  # a round changed nothing (see the guard)
SWEEP_EMPTY = 'empty'          # f2c_state.json holds no stem
SWEEP_AGENT_FAILED = AGENT_FAILED          # agent call failed — stop the sweep


def _load_or_init_state(ctx) -> dict[str, str]:
    stem_status = st.load_state(ctx.state_path)
    if not stem_status:
        log.action("f2c_state.json missing — nothing to sweep",
                   action=Action.WARN)
    return stem_status


def _set_all_pass(ctx, pre_sweep: dict[str, str] | None = None
                  ) -> dict[str, str]:
    """Back up the restore anchor and force every stem to PASS.

    *pre_sweep* is WHAT GETS BACKED UP: the caller's conversion table, read
    once before the sweep's first round.  It is passed explicitly because
    from round 2 on the on-disk table IS the all-PASS working table this
    function wrote — backing THAT up would make :func:`_restore_state`
    reinstate the sweep's own lie (every stem PASS) instead of the caller's
    real conversion state, and a caller that continues with the all-PASS
    table (the EDD loop's state load, find_bad_apples' suspect selection)
    would do nothing.  ``None`` backs up the on-disk table, which is correct
    for a caller that runs the sweep only once.

    The WORKING table is nevertheless re-read from disk rather than taken
    from *pre_sweep*: a reconvert inside a round can add stems, and each of
    them has to build as C++ too.
    """
    stem_status = st.load_state(ctx.state_path) or {}
    backup_src = stem_status if pre_sweep is None else pre_sweep
    if backup_src:
        backup = ctx.target_dir / BACKUP_SUFFIX
        st.save_state(backup, backup_src)
        log.action(f"backed up state → {backup}", action=Action.INFO)
    for k in stem_status:
        stem_status[k] = st.STATE_PASS
    st.save_state(ctx.state_path, stem_status)
    return stem_status


def _clean_previous_round(ctx) -> None:
    """Remove this flow's own per-round residue before the round rewrites it.

    Called at the START of every round, before ``_set_all_pass`` and before
    the build — never at the round's end.  A round that dies mid-way (an
    exception, a killed agent) never reaches its end, so end-of-round
    cleanup would miss exactly the round that needs it; cleaning first is
    also what makes the ordering correct here, because the backup is one of
    the files `_set_all_pass` is about to write (cleaning after it would
    delete the backup this round just wrote).  Same rule as the reconvert
    choke point: purge BEFORE generating, never after.

    Only files this flow writes and rewrites every round are removed:

      * ``<target>/f2c_state.sweep_backup.json`` — the previous round's
        backup of the pre-sweep table; ``_set_all_pass`` writes it again.
      * the sweep's own ``f2c_log/baseline.log`` — the previous round's
        build output, handed to the fix agent.  It is named here rather than
        read from ``ctx.log_path`` because at round 1 another stage may
        still own ``ctx.log_path`` (``edd_fix_f2c_failures`` leaves the
        pipeline log there), and deleting that would destroy the
        conversion's own error record.

    Never touched: the corpus sources, ``cpp_candidates/``, ``build_curr/``,
    the stem and todo tables — those are the chain's own
    state, not this flow's residue.
    """
    backup = ctx.target_dir / BACKUP_SUFFIX
    if backup.exists():
        backup.unlink()
    log_dir = getattr(ctx, 'log_dir', None)
    round_log = (Path(log_dir) / 'baseline.log') if log_dir else None
    if round_log is not None and round_log.exists():
        round_log.unlink()


_GENERIC_LINKER_WRAPPERS = (
    'collect2: error: ld returned',
    'clang: error: linker command failed',
)
_LINKER_DETAIL_MARKERS = (
    'undefined reference to ',
    'multiple definition of ',
    'undefined symbol:',
    'duplicate symbol',
    'cannot find -l',
)


def _extract_diagnostic_lines(output: str) -> list[str]:
    """Return deduplicated sorted compiler and linker diagnostic lines.

    Excludes bare generic linker wrapper lines (e.g. ``collect2: error: ld returned``)
    so distinct link errors with missing/changed symbol names never collide on
    the wrapper line alone.
    """
    specific: set[str] = set()
    for raw in output.splitlines():
        line = raw.strip()
        if not line:
            continue
        if any(w in line for w in _GENERIC_LINKER_WRAPPERS):
            continue
        if (': error:' in line
                or ': fatal error:' in line
                or any(m in line for m in _LINKER_DETAIL_MARKERS)):
            specific.add(line)
    return sorted(specific)


def _failure_signature(output: str, fail_status: str) -> tuple[str, str]:
    """One round's build failure, fingerprinted by the build's own output.

    The no-progress guard compares this to the previous round's, so "the fix
    changed nothing" is answered by what the compiler/linker said — not by
    counting rounds. Specific compiler error lines and linker symbol lines are
    used when present; bare generic wrappers (``collect2: error: ld returned``)
    without specific symbol lines fall back to a full-output digest so distinct
    link failures never collide.
    """
    lines = _extract_diagnostic_lines(output)
    if lines:
        return fail_status, '\n'.join(lines)
    return fail_status, hashlib.sha1(
        output.encode('utf-8', errors='replace'),
    ).hexdigest()


def _restore_state(ctx) -> bool:
    """Put back the table :func:`_set_all_pass` backed up.

    The sweep needs every stem PASS (that IS the all-C++ build), but that
    table is a lie about the conversion: a caller that continues with its
    own flow — the EDD loop's state load, find_bad_apples' suspect
    selection — would see every stem converted and do nothing.  Restoring
    the pre-sweep table is the only authoritative way back, because it is
    the table the caller's own conversion wrote; re-deriving it from the
    artifacts would be a second, disagreeing definition of "converted".

    Returns False when there was no pre-existing state to restore.
    """
    backup = ctx.target_dir / BACKUP_SUFFIX
    if not backup.exists():
        return False
    st.save_state(ctx.state_path, st.load_state(backup))
    log.action(f"restored stem state from {backup.name} "
               f"(pre-sweep conversion state)", action=Action.INFO)
    return True


def _build_all_cpp(ctx, stem_status: dict[str, str]) -> tuple[bool, str]:
    """Build every stem from its .cpp (PASS+WIP == the whole tree)."""
    # Single choke point for missing/stale cpp_candidates: purge +
    # reconvert + overlay refresh, with the one timestamped [F2C] log
    # line — never write a hand-rolled convert here.
    reconcile.ensure_current(ctx)
    state = {'stem_status': stem_status}
    ok, output = ctx.builder._build_mixed(
        ctx.build_curr, state, ctx.args.jobs, ctx.fflags, ctx.cxxflags,
        clean=False, incremental=ctx.incr,
        cpp_candidates_dir=ctx.cpp_candidates)
    return ok, output


def _build_and_maybe_benchmark(ctx, stem_status,
                               benchmark: bool | None = None) -> tuple[bool, str, str]:
    """Build all C++; with benchmarking also run the suite.

    Returns ``(ok, output, fail_status)`` — fail_status is the trigger
    status for the fix flow: BUILD_FAIL on a compile error, or the
    benchmark status (DIFF/TIMEOUT/CRASHED) when the build compiled but
    the numbers drifted.  Without benchmarking a successful build is the
    end of the sweep.

    *benchmark* is the caller's decision; ``None`` reads the CLI's own
    ``ctx.args.benchmark`` flag.
    """
    if benchmark is None:
        benchmark = getattr(ctx.args, 'benchmark', False)
    ok, output = _build_all_cpp(ctx, stem_status)
    if not ok:
        return False, output, st.STATE_BUILD
    if not benchmark:
        return True, output, ''
    # The plan resolves its own target (see edd_mods.bl_build_bench); the
    # `<tree>/bin/<binary_name>` convention is a guess that is wrong for a
    # library and for a tree corpus.
    bench_output, bench_ok = bench.run_benchmark_suite(
        None, cfg=ctx.cfg, origin_dir=ctx.origin_dir,
        build_dir=ctx.build_curr)
    output += '\n' + bench_output
    bc = count.BenchCounts.parse(bench_output)
    if bc.crash > 0:
        status = st.STATE_CRASHED
    elif bc.timeout > 0:
        status = st.STATE_TIMEOUT
    elif bc.diff > 0:
        status = st.STATE_DIFF
    elif bench_ok:
        return True, output, ''
    else:
        status = st.STATE_DIFF  # benchmark failed without countable lines
    log.action(f"benchmark {bc.format(status)} — entering fix flow",
               action=Action.INFO)
    return False, output, status


def _run_baseline_fix(ctx, build_output: str,
                      fail_status: str = st.STATE_BUILD) -> str:
    """Triage one failure via the error-to-test baseline flow.

    *fail_status* is the trigger status (BUILD_FAIL for a compile error,
    or DIFF/TIMEOUT/CRASHED when ``--benchmark`` found a non-PASS suite).
    Sets the baseline context the fix_flow modules expect (virtual
    BASELINE_KEY, baseline=True → error_to_test_baseline template), runs
    the flow (extract gap test → commit → tdd_loop clears todo → reconvert
    → keep WIP), and returns the fix outcome ('done'/'retry'/'giveup').
    """
    from edd.modules.error_to_test_mods import fix_flow
    ctx.log_dir.mkdir(parents=True, exist_ok=True)
    ctx.log_path = ctx.log_dir / 'baseline.log'
    log.write_log(ctx.log_path, build_output)

    ctx.baseline = True
    ctx.key = st.BASELINE_KEY
    ctx.stem = 'baseline'
    ctx.fail_status = fail_status
    # For a compile error the error lines are the triage summary
    # (file:line:col); for a benchmark failure the FAIL/CRASHED/TIMEOUT
    # lines are.
    err_lines = [line.strip() for line in build_output.splitlines()
                 if ': error:' in line or line.strip().startswith(
                     ('CRASHED', 'TIMEOUT', 'SLOW', 'FAIL '))]
    ctx.fail_details = '; '.join(err_lines[:10]) if err_lines \
        else fail_status
    # Per-attempt budget: each sweep round is an independent fix attempt.
    ctx.fix_attempts[st.BASELINE_KEY] = 0
    ctx.fix_outcome = 'retry'
    sig = run_flow(ctx, fix_flow(ctx))
    # The virtual baseline key must never persist into f2c_state.json.
    ctx.stem_status.pop(st.BASELINE_KEY, None)
    ctx.save()
    if sig == PAUSED:
        return PAUSED
    if sig == AGENT_FAILED:
        # Agent call failed: stop the sweep.  Do NOT record giveup, do
        # NOT let the loop rebuild — the caller maps this to a stop.
        ctx.fix_outcome = AGENT_FAILED
        return ctx.fix_outcome
    if sig == ABORT:
        ctx.fix_outcome = 'giveup'
    return ctx.fix_outcome


def sweep_all_cpp_to_build(ctx, *, max_iterations: int | None = None,
                           benchmark: bool | None = None,
                           all_pass: bool = True,
                           restore_state: bool = False) -> str:
    """Build the whole tree as C++ and repair it until it compiles.

    The ONE implementation of the sweep loop: ``main`` (the CLI) and
    ``edd_mods.edd_fix_build_failures`` (the BUILD_FAIL phase of the
    edd/find_bad_apples fix flow) both call it.

    *all_pass* forces every stem to PASS first — which is what "build the
    whole tree as C++" means, and what the BUILD_FAIL phase requires;
    the CLI's ``--all-pass`` flag is the same switch.  *restore_state*
    puts the pre-sweep table back when the sweep ends (any verdict), so a
    caller that continues with its own flow reads its OWN conversion
    state instead of the all-PASS table.  The CLI leaves it False: its
    documented contract is that the table is left all-PASS and the caller
    restores or regenerates it.

    *max_iterations* is a budget, and the default is NO BUDGET (``None``):
    the sweep runs until the tree builds.  Only the standalone CLI passes
    one (``--max-iterations``), and only an explicitly-given budget can
    produce SWEEP_EXHAUSTED.  What ends an unbudgeted sweep is progress:

      * SWEEP_PASS      — the build (and, with *benchmark*, the suite) went
                          green;
      * SWEEP_GIVEUP    — the fix flow itself aborted;
      * SWEEP_NO_PROGRESS — a round left the build failing with the SAME
                          signature as the previous round, i.e. the fix
                          moved nothing.  WITHOUT THIS GUARD AN UNFIXABLE
                          COMPILE ERROR WOULD LOOP HERE FOREVER, because
                          there is no iteration budget to run out.  It is
                          the same "a round that converted nothing stops
                          the loop" guarantee ``edd_fix_f2c_failures``
                          gives — progress, not a round count.

    *benchmark* (``None`` reads ``ctx.args.benchmark``) selects compile-only
    vs build+benchmark.  The edd/bisect callers have no ``--benchmark``
    flag, so ``getattr(ctx.args, 'benchmark', False)`` is False there and
    phase ② repairs BUILD FAILURES only — the benchmark belongs to phase ③.

    Returns one of SWEEP_PASS / SWEEP_GIVEUP / SWEEP_EXHAUSTED /
    SWEEP_NO_PROGRESS / SWEEP_EMPTY.
    """
    if benchmark is None:
        benchmark = getattr(ctx.args, 'benchmark', False)
    try:
        # The caller's own conversion table, read HERE and only here: the
        # backup (see _set_all_pass) and the EMPTY check both want it, and
        # from round 1 on the on-disk table is this sweep's all-PASS working
        # table, so this is the last moment it can be read.
        pre_sweep = _load_or_init_state(ctx)
        if not pre_sweep:
            log.action("no stems to sweep (empty f2c_state.json)",
                       action=Action.ERROR)
            # Leave nothing of this flow behind: a backup stranded by an
            # earlier, aborted run must not be restored over the caller's
            # state when the `finally` below runs.
            _clean_previous_round(ctx)
            return SWEEP_EMPTY
        prev_sig = None
        round_no = 0
        while True:
            round_no += 1
            if max_iterations is not None and round_no > max_iterations:
                log.action(f"iteration budget ({max_iterations}) exhausted",
                           action=Action.FAIL)
                return SWEEP_EXHAUSTED
            _clean_previous_round(ctx)
            ctx.stem_status = dict(
                _set_all_pass(ctx, pre_sweep) if all_pass else pre_sweep)
            log.raw(f"\n{'=' * 60}")
            log.raw(f"{log.ts()} sweep round {round_no}"
                    + (f"/{max_iterations}" if max_iterations is not None
                       else "")
                    + f" — building {len(ctx.stem_status)} stems as C++"
                    + (" + benchmark" if benchmark else ""))
            ok, output, fail_status = _build_and_maybe_benchmark(
                ctx, ctx.stem_status, benchmark)
            if ok:
                log.action("pure-C++ build"
                           + (" + benchmark" if benchmark else "")
                           + f" SUCCEEDED after {round_no} round(s)",
                           action=Action.OK)
                return SWEEP_PASS
            sig = _failure_signature(output, fail_status)
            if sig == prev_sig:
                log.action(f"no progress — the build still fails with the "
                           f"same {fail_status} signature as the previous "
                           f"round; leaving the remaining BUILD_FAIL stems "
                           f"to the per-stem phase", action=Action.FAIL)
                return SWEEP_NO_PROGRESS
            prev_sig = sig
            log.action(f"{fail_status} — triaging (round {round_no})",
                       action=Action.FAIL)
            outcome = _run_baseline_fix(ctx, output, fail_status)
            if outcome == PAUSED:
                return PAUSED
            if outcome == AGENT_FAILED:
                log.action("agent call failed — stopping the sweep",
                           action=Action.FAIL)
                return SWEEP_AGENT_FAILED
            if outcome == 'giveup':
                log.action("fix flow gave up — aborting sweep",
                           action=Action.FAIL)
                return SWEEP_GIVEUP
            log.action(f"fix outcome {outcome} — rebuilding ...",
                       action=Action.INFO)
    finally:
        # Restore on EVERY exit (pass, giveup, exhausted, no-progress,
        # empty, and an exception out of the build): the all-PASS table is
        # this sweep's private working state and must never outlive it for a
        # caller that continues.
        if restore_state:
            _restore_state(ctx)


def main() -> int:
    ap = argparse.ArgumentParser(
        description='full-cpp sweep v2 — all-stems-C++ build + compile-error repair')
    ap.add_argument('--config', '-c', default='f2c_nastran95.json',
                    help='Path to project JSON config')
    ap.add_argument('--all-pass', action='store_true',
                    help='Temporarily set every stem to PASS (backup first)')
    ap.add_argument('--build-dir', default=None,
                    help='Build dir (default: <target>/curr)')
    ap.add_argument('--benchmark', action='store_true',
                    help='After a successful build, run the benchmark suite '
                         'too; a non-PASS benchmark (DIFF/TIMEOUT/CRASHED) '
                         'also enters the fix flow (default: compile errors '
                         'only)')
    ap.add_argument('--max-iterations', type=int, default=50,
                    help='Max build→fix rounds (default 50; CLI only — the '
                         'embedded BUILD_FAIL phase runs unbudgeted and is '
                         'ended by progress instead)')
    agent_choices = list_agent_names()
    ap.add_argument('--agent', default=agent_choices[0], choices=agent_choices,
                    help='Agent profile name (default: config.json first profile)')
    ap.add_argument('--mode', '-m', choices=['debug', 'release'], default='debug',
                    help='Build mode')
    args = ap.parse_args()

    cfg = config.load_config(Path(args.config))
    # All logical cores, always (see runner._resolve_jobs).
    from edd import runner
    args.jobs = runner._resolve_jobs(None)

    log_path = Path(cfg['target_dir']) / 'full_cpp_sweep.log'
    events.rotate_log(log_path)
    log.install_tee(log_path)
    log.reset_ts()
    log.action(f"Config: {Path(args.config).name}", action=Action.INFO)
    log.action(f"Target: {cfg['target_dir']}", action=Action.INFO)

    ctx = EddContext(cfg, args)
    if args.build_dir:
        ctx.build_curr = Path(args.build_dir)
        ctx.build_curr.mkdir(parents=True, exist_ok=True)
        ctx.use_latest = False

    outcome = sweep_all_cpp_to_build(
        ctx, max_iterations=args.max_iterations, benchmark=args.benchmark,
        all_pass=args.all_pass, restore_state=False)
    if outcome == PAUSED:
        return PAUSE_EXIT_CODE
    if outcome == SWEEP_AGENT_FAILED:
        return AGENT_EXIT_CODE
    return 0 if outcome == SWEEP_PASS else 1


if __name__ == '__main__':
    sys.exit(main())
