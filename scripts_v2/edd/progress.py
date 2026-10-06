"""
Live test progress display — single policy module.

Encapsulates everything about HOW results are shown so the display can
change without touching the runner:

  - ``TestProgress``: per-phase live progress bar.  Each pipeline stage
    (convert / fortran build / cpp build / ctest diff) is its OWN
    ``[k/N]`` counter starting from 0.  The bar shows ``[phase k/N]
    <stem>: <operation>`` — the CURRENT stem and the operation being
    performed on it; result counts live ONLY in the final summary table.
    When a phase completes, its final counter stays on screen (a
    permanent phase line).  FAIL events print a permanent line too.
  - ``summary_table``: the one place counts are shown — v1-style grouped
    table (Test/Convert/Unit × Total/PASS/DIFF/FAIL/Skip + Total),
    Total = unique stems (worst status across configs).

The runner only reports phase begin/done and per-result events; it never
formats output.
"""

from __future__ import annotations

import sys
from collections import Counter

from alcorpora.verify import log
from alcorpora.verify.log import Action
from . import runner


# Statuses that take a permanent line (everything else just bumps the bar).
FAIL_STATUSES = {runner.DIFF, runner.BUILD_FAIL, runner.TIMEOUT,
                 runner.NOT_FOUND, runner.CONVERT_FAIL,
                 runner.CPP_BUILD_FAIL, runner.FORTRAN_BUILD_FAIL}

_STATUS_COLOR = {
    runner.PASS: 'green',
    runner.DIFF: 'yellow',
    runner.BUILD_FAIL: 'red',
    runner.CONVERT_FAIL: 'red',
    runner.CPP_BUILD_FAIL: 'red',
    runner.FORTRAN_BUILD_FAIL: 'yellow',
    runner.TIMEOUT: 'yellow',
    runner.NOT_FOUND: 'red',
}

# Worst-first ordering used to fold a stem's status across configs.
# Earlier in the convert → build → run chain ranks worse: a convert failure
# is more fundamental than a run mismatch.
_STATUS_RANK = {
    runner.NOT_FOUND: 8,
    runner.CONVERT_FAIL: 7,
    runner.CPP_BUILD_FAIL: 6,
    runner.FORTRAN_BUILD_FAIL: 5,
    runner.TIMEOUT: 4,
    runner.BUILD_FAIL: 3,
    runner.DIFF: 2,
    runner.PASS: 1,
    runner.SKIP: 0,
}


class TestProgress:
    """Per-phase live progress bar; counts live only in the summary table.

    Usage::

        prog = TestProgress(verbose=True)
        runner.run_all(..., on_result=prog.update,
                            on_phase=prog.phase, on_op=prog.operating)
        prog.finish(results)

    ``phase(name, total)`` starts a phase counter from 0 and (once the
    phase ends) prints its final ``[name k/N]`` permanently.
    ``operating(stem, op)`` updates the bar's current stem+operation.
    ``update(result)`` folds into the stem table (worst status across
    configs) and prints a permanent FAIL line when the result fails.
    """

    def __init__(self, verbose: bool = True):
        self.verbose = verbose
        self._cfg = ''            # current config label, e.g. 'i4_gfortran'
        # current phase progress (reset on every phase())
        self.phase_name = ''
        self._phase_total = 0
        self._phase_done = 0
        self._phase_open = False       # True while the phase bar is live
        # current stem + operation shown on the bar
        self._cur_stem = ''
        self._cur_op = ''
        # stem-level results (unique test name → worst status across cfgs)
        self.stems: dict = {}
        self._bar_dirty = False

    def set_config(self, cfg: str) -> None:
        """Record the config (e.g. 'i4_gfortran') for phase markers."""
        self._cfg = cfg

    # ── runner hooks ─────────────────────────────────────────────

    def phase(self, name: str, total: int) -> None:
        """Close the previous phase (its final counter stays on screen),
        then start a new phase counting from 0."""
        self._end_phase()
        self.phase_name = name
        self._phase_total = total
        self._phase_done = 0
        self._phase_open = True
        self._cur_stem = ''
        self._cur_op = ''
        # Phase markers print in every mode (not just verbose): they are
        # permanent stage boundaries, not the live progress bar.  They go
        # through log.action(Action.INFO) so they share the unified
        # timestamped format
        # ([HH:MM:SS +step(total)] [INFO] ...).
        self._clear_bar()
        log.action(f"── BEGIN {name} [{self._cfg}] ──", action=Action.INFO)
        # Reset the step clock after the BEGIN marker so the END marker's
        # ``+step`` shows this phase's own elapsed time (delta from BEGIN),
        # not the process-total.
        log.reset_step_ts()
        self._render_bar()

    def phase_done(self, n: int = 1) -> None:
        """Advance the current phase's counter by ``n`` (default 1)."""
        self._phase_done += n
        self._render_bar()

    def end_phase(self) -> None:
        """Explicitly close the current phase (prints its final counter)."""
        self._end_phase()

    def operating(self, stem: str, op: str) -> None:
        """Show the current stem + operation on the bar."""
        self._cur_stem = stem
        self._cur_op = op
        self._render_bar()

    def update(self, result) -> None:
        """Fold *result* into the stem table; print a permanent FAIL line.

        The FAIL line prints only in verbose mode (live during the run);
        non-verbose prints the failure list once in :meth:`finish` — the
        unconditional print here would otherwise duplicate every failure.
        """
        cur = self.stems.get(result.test)
        if cur is None or _STATUS_RANK.get(result.status, 0) > \
                _STATUS_RANK.get(cur, 0):
            self.stems[result.test] = result.status
        if result.status in FAIL_STATUSES and self.verbose:
            self._clear_bar()
            log.raw(self._fail_line(result))
            self._render_bar()

    # ── rendering ────────────────────────────────────────────────

    def _fail_line(self, result) -> str:
        tag = log.color(result.status, _STATUS_COLOR.get(result.status, 'red'))
        return (f"{tag:<11} {result.test} [{result.config}]"
                + (f" {result.detail}" if result.detail else ""))

    def _end_phase(self) -> None:
        """If a phase bar is live, print its final counter permanently."""
        if self._phase_open:
            self._clear_bar()
            log.action(f"── END {self.phase_name} [{self._cfg}] "
                       f"({self._phase_done}/{self._phase_total}) ──",
                       action=Action.INFO)
            self._phase_open = False

    def _render_bar(self) -> None:
        """Refresh the single progress line in place.

        Format: ``[k/N] op... stem`` — e.g. ``[123/933] converting... foo.f``.
        The operation comes first, the current stem last; the phase name
        is not shown on the bar (it is implied by the operation).
        """
        if not self.verbose:
            return
        bar = (f"[{self._phase_done:>4}/{self._phase_total}]"
               f" {self._cur_op or '...'}")
        if self._cur_stem:
            bar += f" {self._cur_stem}"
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
        """Close the last phase, then failure list + summary table.

        Verbose mode already printed each failure permanently as it
        happened — do NOT re-print here (no duplication).  Non-verbose
        mode has no live bar, so the failure list is printed now.  Counts
        live ONLY in the summary table."""
        self._end_phase()
        if self.verbose:
            sys.stdout.write('\n')
            sys.stdout.flush()
        else:
            for r in results:
                if r.status in FAIL_STATUSES:
                    log.raw(self._fail_line(r))
        log.action(runner_summary(results), action=Action.INFO)
        summary_table(results)


def runner_summary(results: list) -> str:
    """One-line count summary (kept here so display logic is one module)."""
    return _runner_count_summary(results)


def _runner_count_summary(results: list) -> str:
    c = Counter(r.status for r in results)
    labels = [
        (runner.PASS, 'PASS', 'green'),
        (runner.DIFF, 'DIFF', 'yellow'),
        (runner.CONVERT_FAIL, 'CONVERT_FAIL', 'red'),
        (runner.CPP_BUILD_FAIL, 'CPP_BUILD_FAIL', 'red'),
        (runner.FORTRAN_BUILD_FAIL, 'FORTRAN_BUILD_FAIL', 'yellow'),
        (runner.BUILD_FAIL, 'BUILD_FAIL', 'red'),
        (runner.TIMEOUT, 'TIMEOUT', 'yellow'),
        (runner.NOT_FOUND, 'NOT_FOUND', 'red'),
        (runner.SKIP, 'SKIP', ''),
    ]
    parts = []
    for status, name, color_name in labels:
        n = c.get(status, 0)
        if n:
            parts.append(f"{log.color(str(n), color_name)} {name}")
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
    configs) — the ONLY place counts are shown.

    Mirrors the v1 final Results table, where each row
    counts one test name.
    """

    def _group(name):
        k = runner.classify_test(name)
        if k == runner.KIND_CODEGEN_CHECK:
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
        nfail = (c.get(runner.CONVERT_FAIL, 0)
                 + c.get(runner.CPP_BUILD_FAIL, 0)
                 + c.get(runner.FORTRAN_BUILD_FAIL, 0)
                 + c.get(runner.BUILD_FAIL, 0) + c.get(runner.TIMEOUT, 0)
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
