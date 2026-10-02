"""A corpus that verifies ITSELF is judged by two authorities, not one.

LAPACK ships no golden: its drivers compute their own residuals and print
them, and a summary test aggregates the tally.  So the verdict comes from
reading that table — and the whole danger of a self-verifying corpus is that
a run whose output never reached the reader is green on every count it could
not see.

The rule is five conjuncts, and the corpus's own program stated them:

    failed == 0
    and passed > 0
    and lap["run"] > 0 and blas["run"] > 0        # the table WAS read
    and lap["numerr"] == 0 and lap["otherr"] == 0
    and blas["numerr"] == 0 and blas["otherr"] == 0

Each of those is pinned here SEPARATELY against the committed plan, because a
lazy ``self_report`` implementation keeps the two obvious ones (zero errors)
and drops the rest — and then a suite that printed nothing is green.

The mechanism must also do what the corpus's own script could not: actually
record and read the reference metric.  ``reference.json`` is written by
nothing today and read by nobody.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts_v2.edd import bench_suite
from scripts_v2.verification_plan import Golden, Run, Target, VerificationPlan

#: The section-heading pattern, exactly as the corpus's own reader declares
#: it.  The mechanism is given the PATTERN, never a list of names.
_SECTION_RE = r'^-+\s*(LAPACK|BLAS)\b.*$'

#: LAPACK's REAL summary, copied from the corpus's own captured sample — the
#: one its program verified its parser against before it was retired.  A
#: fixture invented here would only prove the reader agrees with its author.
#:
#: Note the shape: the section NAME is on a dashes-wrapped heading line of its
#: own, and the counts are on the precision rows beneath it, of which
#: `ALL PRECISIONS` is the section total.
_SAMPLE = (
    " ----------------- LAPACK: Default API and Extended API (_64) ----------------- \n"
    "  SUMMARY                nb test run      numerical error          other error\n"
    "  ==================   =============   ==================   ==================\n"
    "  REAL                       1630755          0   (0.00%)          0   (0.00%)\n"
    "  DOUBLE PRECISION           1631577          0   (0.00%)          0   (0.00%)\n"
    "  COMPLEX                    1090511          0   (0.00%)          0   (0.00%)\n"
    "  COMPLEX16                  1091578          0   (0.00%)          0   (0.00%)\n"
    "  --> ALL PRECISIONS         5444421          0   (0.00%)          0   (0.00%)\n"
    " ------------------ BLAS: Default API and Extended API (_64) ------------------ \n"
    "  --> ALL PRECISIONS          315872          0   (0.00%)          0   (0.00%)\n"
    "100% tests passed, 0 tests failed out of 215\n"
)

#: The same sample as ``ctest -V`` delivers it: every line carries a
#: ``<n>: `` prefix.
_TABLE = ''.join(f'12: {ln}' for ln in _SAMPLE.splitlines(True))


def _table(lap_numerr=0, blas_numerr=0, lap_run=5444421, blas_run=315872,
           failed=0, total=215) -> str:
    """The real sample with one value changed, for the negative cases."""
    out = _TABLE
    out = out.replace('--> ALL PRECISIONS         5444421',
                      f'--> ALL PRECISIONS         {lap_run}')
    out = out.replace('--> ALL PRECISIONS          315872',
                      f'--> ALL PRECISIONS          {blas_run}')
    if lap_numerr:
        out = out.replace(
            f'--> ALL PRECISIONS         {lap_run}          0',
            f'--> ALL PRECISIONS         {lap_run}          {lap_numerr}')
    if blas_numerr:
        out = out.replace(
            f'--> ALL PRECISIONS          {blas_run}          0',
            f'--> ALL PRECISIONS          {blas_run}          {blas_numerr}')
    if failed:
        out = out.replace('0 tests failed', f'{failed} tests failed')
    if total != 215:
        out = out.replace('out of 215', f'out of {total}')
    return out


def _plan(**over) -> VerificationPlan:
    kw = dict(
        plan_version=1,
        target=Target(kind='tree'),
        cases={'kind': 'build_system_tests', 'tests': 'protocol.tests'},
        inputs={},
        staging=(),
        run=Run(kind='suite', argv=('ctest', '-V'), cwd='{target}',
                jobs=8, exit_accept=(0,), case_timeout_s=60),
        produced=(),
        golden=Golden(source='none', root='{origin}', path='',
                      stamp='self_verifying.origin'),
        assertions=(
            {'kind': 'self_report', 'in': 'suite_stdout',
             'section_pattern': _SECTION_RE, 'total_label': 'ALL PRECISION',
             'require_min': {'run': 1}, 'require_zero': ['numerr', 'otherr']},
            {'kind': 'self_report', 'in': 'suite_stdout',
             'reader': {'pattern':
                        r'(?P<pct>[\d.]+)%\s+tests passed,\s+'
                        r'(?P<failed>\d+)\s+tests failed out of\s+'
                        r'(?P<total>\d+)'},
             'require_min': {'total': 1}, 'require_zero': ['failed']},
        ),
        report={'repeats': 1},
        summary={'require_zero': ('diff', 'crash', 'timeout'),
                 'require_min': {'pass': 1}},
    )
    kw.update(over)
    return VerificationPlan(**kw)


# ── the table reader ──────────────────────────────────────────

def test_a_clean_table_is_read_per_section():
    got = bench_suite.read_table(_TABLE, _SECTION_RE, 'ALL PRECISION')

    assert got['LAPACK']['run'] == 5444421
    assert got['BLAS']['run'] == 315872


def test_the_ctest_VERBOSE_line_prefix_is_stripped():
    """``ctest -V`` prefixes every line with ``<n>: ``.

    Without stripping it "every count reads 0 — a verdict with no checks
    behind it", which is measured, not hypothetical.
    """
    assert '5444421' in str(bench_suite.read_table(_TABLE, _SECTION_RE, 'ALL PRECISION'))


# ── each conjunct, separately ─────────────────────────────────

def test_an_unread_table_is_NOT_a_pass():
    """The conjunct that makes the others mean anything.

    A suite whose output never reached the reader leaves ``run`` at 0, and
    every error count at 0 too — so without ``run > 0`` the emptiest possible
    run is the greenest.
    """
    e = bench_suite.check_self_reports(_plan(), _table(lap_run=0, blas_run=0))
    assert e, 'a table with no checks behind it passed'


def test_a_numerical_error_is_NOT_a_pass():
    e = bench_suite.check_self_reports(_plan(), _table(lap_numerr=7))
    assert e and 'numerr' in str(e)


def test_a_numerical_error_in_ONLY_ONE_section_is_NOT_a_pass():
    """The two sections are independent authorities; neither may be dropped."""
    e = bench_suite.check_self_reports(_plan(), _table(blas_numerr=3))
    assert e and 'BLAS' in str(e)


def test_a_failing_ctest_test_is_NOT_a_pass():
    e = bench_suite.check_self_reports(_plan(), _table(failed=1))
    assert e and 'failed' in str(e)


def test_a_summary_that_read_NO_tests_is_NOT_a_pass():
    e = bench_suite.check_self_reports(_plan(), _table(total=0))
    assert e


def test_the_clean_table_passes():
    assert bench_suite.check_self_reports(_plan(), _TABLE) == []


def test_the_MAGNITUDES_are_floors_not_just_nonzero():
    """5,444,421 LAPACK checks and 315,872 BLAS checks are the corpus's size.

    A reader that found *a* table — any table — would pass a suite that ran a
    fraction of its drivers.  These are asserted as FLOOR BOUNDS, so a run
    that lost an order of magnitude cannot read as clean.
    """
    plan = _plan(assertions=(
        {'kind': 'self_report', 'in': 'suite_stdout',
         'section_pattern': _SECTION_RE, 'total_label': 'ALL PRECISION',
         'require_min': {'run': 300000}, 'require_zero': ['numerr', 'otherr']},
    ))
    # Both sections clear their floor at the real magnitudes (LAPACK 5,444,421
    # and BLAS 315,872) …
    assert bench_suite.check_self_reports(plan, _table()) == []
    # … and a run that lost an order of magnitude in EITHER does not.
    assert bench_suite.check_self_reports(plan, _table(lap_run=1000))
    assert bench_suite.check_self_reports(plan, _table(blas_run=100))


# ── the reference metric: written AND read ────────────────────

def test_a_reference_metric_is_recorded_and_then_compared(tmp_path):
    """``reference.json`` is dead code today — nothing writes it and nothing
    reads it.  A metric that exists only as a writer is not a criterion."""
    origin = tmp_path / 'origin'
    origin.mkdir()

    bench_suite.record_reference(
        origin, {'driver_cpu_s': 12.0}, runs=3, statistic='median')
    assert (origin / 'reference.json').is_file()

    got = bench_suite.compare_metric(origin, 'driver_cpu_s', 12.5, ratio=1.10)
    assert got == [], 'a metric within the ratio must pass'
    bad = bench_suite.compare_metric(origin, 'driver_cpu_s', 20.0, ratio=1.10)
    assert bad, 'a metric far outside the ratio must fail'


def test_a_metric_with_no_reference_is_not_silently_ok(tmp_path):
    """Absent is not "fine": it is a criterion that cannot be evaluated."""
    origin = tmp_path / 'origin'
    origin.mkdir()

    e = bench_suite.compare_metric(origin, 'driver_cpu_s', 12.0, ratio=1.10)
    assert e and 'reference' in str(e).lower()


def test_the_median_of_several_runs_is_what_is_stored(tmp_path):
    """A single reading is not a reference; the corpus's own script took a
    median of five, for the reason any timing needs one."""
    origin = tmp_path / 'origin'
    origin.mkdir()

    bench_suite.record_reference(origin, {'w': [1.0, 5.0, 3.0]}, statistic='median')
    assert bench_suite.reference_value(origin, 'w') == 3.0

    bench_suite.record_reference(origin, {'w': [2.0, 4.0]}, statistic='mean')
    assert bench_suite.reference_value(origin, 'w') == 3.0


def test_a_metric_reduced_from_produced_artifacts(tmp_path):
    """LAPACK's CPU total is a SUM over the drivers' own closing lines.

    That is a reduction over artifacts, not a number in the suite's stdout —
    a different primitive, and the plan declares which.
    """
    logs = tmp_path / 'logs'
    logs.mkdir()
    (logs / 'a.out').write_text(' Total time used =         1.50 seconds\n')
    (logs / 'b.out').write_text(' Total time used =         2.25 seconds\n')

    got = bench_suite.reduce_metric(
        logs, reduce='sum', pattern=r'Total time used =\s*([0-9.]+)\s*seconds')
    assert got == pytest.approx(3.75)


def test_a_reduction_over_NOTHING_is_zero_and_that_is_visible(tmp_path):
    logs = tmp_path / 'logs'
    logs.mkdir()
    assert bench_suite.reduce_metric(
        logs, reduce='sum', pattern=r'Total time used =\s*([0-9.]+)') == 0.0


# ── the plan's shape must match what the runner can do ────────

def test_the_runner_refuses_an_assertion_kind_it_cannot_run(tmp_path):
    """Loudly, never silently — a skipped assertion is a criterion nobody
    applied, which reads exactly like one that passed."""
    plan = _plan(assertions=({'kind': 'vibes', 'path': 'x'},))

    with pytest.raises(bench_suite.PlanRunError, match='vibes'):
        bench_suite._check_assertions(plan, _env(tmp_path), _case(tmp_path))


def _env(tmp_path: Path):
    return bench_suite.Env(target=tmp_path, tree=tmp_path, origin=tmp_path,
                           results=tmp_path / 'results', jobs=1)


def _case(tmp_path: Path):
    return bench_suite.Case(id='c', input=Path(), work=tmp_path)


def test_the_printed_cpu_total_is_never_a_DEFAULT():
    """A corpus whose run took minutes must not report 0.000s.

    Measured: LAPACK printed `Benchmark Total CPU time: 0.000s` while its
    ctest run took 240s.  The per-case path measured its children; the suite
    path measured nothing, and the printer summed the zeros.  This is the
    line the performance comparison reads, so a fabricated zero is worse than
    no line at all — it reads as an extremely fast run.
    """
    import inspect
    from scripts_v2.edd import bench_suite
    src = inspect.getsource(bench_suite._run_suite)

    assert 'getrusage' in src, (
        'the suite path does not measure its own child CPU, so the total it '
        'prints is a default rather than a reading')


def test_the_reader_agrees_with_the_corpus_OWN_readings():
    """The verdict moved, the reading must not have.

    The corpus's own program read this exact sample and asserted these exact
    magnitudes, and its readings were RECORDED before the program was
    retired.  Disagreement here would mean the gate had silently changed its
    criterion, which is the one thing the whole gate rests on.
    """
    import json
    from pathlib import Path
    record = json.loads(
        (Path(__file__).resolve().parent
         / 'comparison_recorded.json').read_text())
    theirs = record['corpora']['lapack']

    mine = bench_suite.read_table(_TABLE, _SECTION_RE, 'ALL PRECISION')

    assert mine['LAPACK'] == {k: v for k, v in theirs['lapack'].items()}
    assert mine['BLAS'] == {k: v for k, v in theirs['blas'].items()}
    # And the magnitudes its own self-check pins, as floor bounds.
    assert theirs['lapack']['run'] == 5444421
    assert theirs['blas']['run'] == 315872
