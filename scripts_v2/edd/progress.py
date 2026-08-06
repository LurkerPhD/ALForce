"""
Live test progress display (v1-style) — single policy module.

Encapsulates everything about HOW results are shown so the display can
change without touching the runner:

  - ``TestProgress``: single-line live progress bar.  PASS/SKIP refresh
    the bar in place (``\\r``, no new line); FAIL (DIFF / BUILD_FAIL /
    TIMEOUT / NOT_FOUND) prints a permanent line that stays on screen.
  - ``summary_table``: v1-style grouped results table (Test / Convert /
    Unit rows × Total/PASS/DIFF/FAIL/Skip columns + Total row).
  - ``render_results``: top-level convenience — failure list (non-verbose)
    then the summary table.

The runner only knows ``on_result(result)``; it never formats output.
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


class TestProgress:
    """Single-line live progress bar with permanent failure lines.

    Usage::

        prog = TestProgress(total=..., verbose=True)
        runner.run_all(..., on_result=prog.update)
        prog.finish(results)

    ``verbose=False`` disables the live bar (failures are still printed
    on their own line so nothing is lost); the summary table is always
    printed by :meth:`finish`.
    """

    def __init__(self, total: int, verbose: bool = True):
        self.total = total
        self.verbose = verbose
        self.done = 0
        self.counts: Counter = Counter()
        self._bar_dirty = False

    # ── runner callback ───────────────────────────────────────────

    def update(self, result) -> None:
        """Called by the runner the moment a result is known."""
        self.done += 1
        self.counts[result.status] += 1
        if not self.verbose:
            return
        if result.status in FAIL_STATUSES:
            # Permanent line, then refresh the bar underneath.
            self._clear_bar()
            log.raw(self._fail_line(result))
            self._render_bar()
        else:
            self._render_bar()

    # ── rendering ────────────────────────────────────────────────

    def _fail_line(self, result, with_index: bool = True) -> str:
        tag = log.color(result.status, _STATUS_COLOR.get(result.status, 'red'))
        head = (f"[{self.done:>4}/{self.total}] " if with_index else "")
        return (f"{head}{tag:<11} {result.test} [{result.config}]"
                + (f" {result.detail}" if result.detail else ""))

    def _render_bar(self) -> None:
        """Refresh the single progress line in place."""
        if not self.verbose:
            return
        c = self.counts
        parts = [f"{log.color(str(c.get(runner.PASS, 0)), 'green')} PASS",
                 f"{log.color(str(c.get(runner.DIFF, 0)), 'yellow')} DIFF",
                 f"{log.color(str(c.get(runner.BUILD_FAIL, 0)), 'red')} "
                 f"BUILD_FAIL",
                 f"{log.color(str(c.get(runner.TIMEOUT, 0)), 'yellow')} "
                 f"TIMEOUT",
                 f"{c.get(runner.SKIP, 0)} SKIP"]
        bar = (f"[{self.done:>4}/{self.total}] " + ', '.join(parts))
        sys.stdout.write('\r' + bar + ' ' * 24)
        sys.stdout.flush()
        self._bar_dirty = True

    def building(self, name: str) -> None:
        """Show the current build target on the bar (v1-style Linking
        feedback) without changing the result counts."""
        if not self.verbose:
            return
        bar = (f"[{self.done:>4}/{self.total}] building {name} ...")
        sys.stdout.write('\r' + bar + ' ' * 40)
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
        bar, so the failure list is printed now."""
        self._clear_bar()
        if self.verbose:
            sys.stdout.write('\n')
            sys.stdout.flush()
        else:
            # No live bar: the failure list is the only per-test output.
            # No [i/n] index (there is no progress notion without -v).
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
    return f"{len(results)} tests: " + ', '.join(parts)


def summary_table(results: list) -> None:
    """v1-style grouped results table (Test/Convert/Unit rows × status
    columns), aggregated across configs.

    Mirrors scripts.bak/run.py's final Results table: category rows
    (Test = run-and-diff e2e, Convert = convert-only, Unit = pytest) with
    Total/PASS/DIFF/FAIL/Skip columns and a Total row.  v2's flat results
    span all (fc, i4/i8) configs, so the table aggregates them.
    """

    def _group(r):
        k = runner.classify_test(r.test)
        if k == runner.KIND_CONVERT_ONLY:
            return 'Convert'
        if k == runner.KIND_UNIT:
            return 'Unit'
        return 'Test'

    rows = {'Test': Counter(), 'Convert': Counter(), 'Unit': Counter()}
    for r in results:
        rows[_group(r)][r.status] += 1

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
    log.raw(f"  {'Results'.center(53)}")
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
