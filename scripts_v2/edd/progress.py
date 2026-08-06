"""
Live test progress display (v1-style) — single policy module.

Encapsulates everything about HOW results are shown so the display can
change without touching the runner:

  - ``TestProgress``: two-dimensional live display.
      * Progress bar ``[target_done/target_total]`` where a TARGET is one
        pipeline unit — convert, Fortran build, C++ build, or the ctest
        diff.  The runner reports each phase's planned target count via
        ``add_targets`` and each completed target via ``target_done``.
      * Results are folded per STEM (unique test name, across configs);
        the final summary table counts stems, not (test × config) rows.
  - ``summary_table``: v1-style grouped results table (Test / Convert /
    Unit rows × Total/PASS/DIFF/FAIL/Skip columns + Total row), where
    Total is the stem count (one row per unique test name, worst status
    across configs).

The runner only calls ``on_result(result)`` / the progress hooks; it
never formats output.
"""

from __future__ import annotations

import sys
from collections import Counter

from . import log
from . import runner


# Statuses that take a permanent line (everything else just bumps the bar).
FAIL_STATUSES = {runner.DIFF, runner.BUILD_FAIL, runner.TIMEOUT,
                 runner.NOT_FOUND}

_STATUS_COLOR = {
    runner.PASS: 'green',
    runner.DIFF: 'yellow',
    runner.BUILD_FAIL: 'red',
    runner.TIMEOUT: 'yellow',
    runner.NOT_FOUND: 'red',
}

# Worst-first ordering used to fold a stem's status across configs.
_STATUS_RANK = {
    runner.NOT_FOUND: 5,
    runner.TIMEOUT: 4,
    runner.BUILD_FAIL: 3,
    runner.DIFF: 2,
    runner.PASS: 1,
    runner.SKIP: 0,
}


class TestProgress:
    """Two-dimensional live progress: target-level bar + stem-level table.

    Usage::

        prog = TestProgress(stem_total=..., verbose=True)
        runner.run_all(..., on_result=prog.update)
        prog.finish(results)

    The runner additionally reports per-phase planned target counts
    (``add_targets``) and per-target completion (``target_done``) so the
    bar reflects convert/build/diff pipeline steps, not just results.
    """

    def __init__(self, stem_total: int, verbose: bool = True):
        self.stem_total = stem_total      # unique test names (table Total)
        self.verbose = verbose
        # target-level progress
        self._target_total = 0            # accumulated planned targets
        self._target_done = 0
        # stem-level results (unique test name → worst status across cfgs)
        self.stems: dict = {}
        self._bar_dirty = False

    # ── runner hooks ─────────────────────────────────────────────

    def add_targets(self, n: int) -> None:
        """Announce ``n`` planned targets for the upcoming phase."""
        self._target_total += n
        self._render_bar()

    def target_done(self, n: int = 1) -> None:
        """Advance the target counter by ``n`` (default 1)."""
        self._target_done += n
        self._render_bar()

    def update(self, result) -> None:
        """Fold *result* into the stem table (worst status wins)."""
        cur = self.stems.get(result.test)
        if cur is None or _STATUS_RANK.get(result.status, 0) > \
                _STATUS_RANK.get(cur, 0):
            self.stems[result.test] = result.status
        if result.status in FAIL_STATUSES:
            self._clear_bar()
            log.raw(self._fail_line(result))
            self._render_bar()

    # ── rendering ────────────────────────────────────────────────

    def _fail_line(self, result, with_index: bool = False) -> str:
        # The live bar already carries [target_done/target_total]; a
        # permanent failure line does not need its own index (it would
        # duplicate the bar and go stale as targets keep completing).
        tag = log.color(result.status, _STATUS_COLOR.get(result.status, 'red'))
        return (f"{tag:<11} {result.test} [{result.config}]"
                + (f" {result.detail}" if result.detail else ""))

    def _render_bar(self) -> None:
        """Refresh the single progress line in place."""
        if not self.verbose:
            return
        c = Counter(self.stems.values())
        parts = [f"{log.color(str(c.get(runner.PASS, 0)), 'green')} PASS",
                 f"{log.color(str(c.get(runner.DIFF, 0)), 'yellow')} DIFF",
                 f"{log.color(str(c.get(runner.BUILD_FAIL, 0)), 'red')} "
                 f"BUILD_FAIL",
                 f"{log.color(str(c.get(runner.TIMEOUT, 0)), 'yellow')} "
                 f"TIMEOUT",
                 f"{c.get(runner.SKIP, 0)} SKIP"]
        bar = (f"[{self._target_done:>4}/{self._target_total}] " + ', '.join(parts))
        sys.stdout.write('\r' + bar + ' ' * 24)
        sys.stdout.flush()
        self._bar_dirty = True

    def _clear_bar(self) -> None:
        """Erase the live bar so a permanent line can be printed."""
        if self.verbose and self._bar_dirty:
            sys.stdout.write('\r' + ' ' * 120 + '\r')
            sys.stdout.flush()
            self._bar_dirty = False

    def finish(self, results: list) -> None:
        """Final newline (bar is stale), then failure list + summary table.

        Verbose mode already printed each failure on its own permanent
        line the moment it was known — do NOT re-print them here (that
        would duplicate every failure).  Non-verbose mode has no live
        bar, so the failure list is printed now.  The table folds results
        per stem (unique test name, worst status across configs)."""
        self._clear_bar()
        if self.verbose:
            sys.stdout.write('\n')
            sys.stdout.flush()
        else:
            for r in results:
                if r.status in FAIL_STATUSES:
                    log.raw(self._fail_line(r, with_index=False))
        log.info(runner_summary(results))
        summary_table(results)


def runner_summary(results: list) -> str:
    """One-line count summary (kept here so display logic is one module)."""
    return _runner_count_summary(results)


def _runner_count_summary(results: list) -> str:
    c = Counter(r.status for r in results)
    parts = [f"{log.color(str(c.get(runner.PASS, 0)), 'green')} PASS",
             f"{log.color(str(c.get(runner.DIFF, 0)), 'yellow')} DIFF",
             f"{log.color(str(c.get(runner.BUILD_FAIL, 0)), 'red')} "
             f"BUILD_FAIL",
             f"{log.color(str(c.get(runner.TIMEOUT, 0)), 'yellow')} TIMEOUT",
             f"{c.get(runner.SKIP, 0)} SKIP"]
    return f"{len(results)} results: " + ', '.join(parts)


def _stem_status(results: list) -> dict:
    """Fold *results* per stem: unique test name → worst status across
    configs (NOT_FOUND > TIMEOUT > BUILD_FAIL > DIFF > PASS > SKIP)."""
    stems: dict = {}
    for r in results:
        cur = stems.get(r.test)
        if cur is None or _STATUS_RANK.get(r.status, 0) > \
                _STATUS_RANK.get(cur, 0):
            stems[r.test] = r.status
    return stems


def summary_table(results: list) -> None:
    """v1-style grouped results table (Test/Convert/Unit rows × status
    columns).  Total counts STEMS (unique test names, worst status across
    configs) — not (test × config) result rows.

    Mirrors scripts.bak/run.py's final Results table, where each row
    counts one test name.
    """

    def _group(name):
        k = runner.classify_test(name)
        if k == runner.KIND_CONVERT_ONLY:
            return 'Convert'
        if k == runner.KIND_UNIT:
            return 'Unit'
        return 'Test'

    stems = _stem_status(results)
    rows = {'Test': Counter(), 'Convert': Counter(), 'Unit': Counter()}
    for name, status in stems.items():
        rows[_group(name)][status] += 1

    def _row(label, c):
        total = sum(c.values())
        npass = c.get(runner.PASS, 0)
        ndiff = c.get(runner.DIFF, 0)
        nfail = (c.get(runner.BUILD_FAIL, 0) + c.get(runner.TIMEOUT, 0)
                 + c.get(runner.NOT_FOUND, 0))
        nskip = c.get(runner.SKIP, 0)
        return (f"{label:<8} {total:>8} {npass:>8} {ndiff:>8} "
                f"{nfail:>8} {nskip:>8}")

    sep = '─' * 53
    hdr = (f"{'':<8} {'Total':>8} {'PASS':>8} {'DIFF':>8} "
           f"{'FAIL':>8} {'Skip':>8}")
    log.raw(f"  {sep}")
    log.raw(f"  {'Results (per stem)'.center(53)}")
    log.raw(f"  {sep}")
    log.raw(f"  {hdr}")
    tot = sum(rows.values(), Counter())
    log.raw(f"  {'─' * 9}{'─' * 9}{'─' * 9}{'─' * 9}{'─' * 9}{'─' * 9}")
    for g in ('Test', 'Convert', 'Unit'):
        if rows[g]:
            log.raw(f"  {_row(g, rows[g])}")
    log.raw(f"  {'─' * 9}{'─' * 9}{'─' * 9}{'─' * 9}{'─' * 9}{'─' * 9}")
    log.raw(f"  {_row('Total', tot)}")
    log.raw(f"  {sep}")
