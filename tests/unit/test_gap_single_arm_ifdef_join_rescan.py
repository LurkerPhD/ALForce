"""NetCDF-Fortran nf_test/util.F (internal_min/internal_max, lines 1240-1366)
and sibling nf_test/test_get.F / nf_test/test_put.F parse hang regression
after commit e1b1d9513.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/util.F (lines 1240-1366)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc (lines 9-47, 142-143)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_get.F (lines 99-282)

Root cause:
  Commit e1b1d9513 added implicit fall-through branches (``cursor.skip_choice()``)
  for single-arm ``#ifdef`` / ``#if`` directives and removed the early skip in
  ``ProductionMachine._join_return_port_choices``. Because a skipped
  fall-through cursor has no choice edge in ``branch.returns``,
  ``_join_candidate_choices`` falls through to scanning the entire
  ``CanonicalSourceInput`` and ``SourceTokenDAG`` (``owner.owner.items``), and
  ``_join_return_port_choices`` evaluates ``self.guards.and_(...)`` and
  ``self._implicit_else_arm(source_choice)`` on every ``SourceChoice`` in the
  file. Both root-DAG visits and guard/SAT work therefore scale quadratically
  O(N^2) with file size rather than linearly O(N), causing multi-minute parse
  hangs on large files with single-arm ``#ifdef`` / ``#if`` blocks and repeated
  ``#include "tests.inc"``.
"""

from __future__ import annotations

from alforce.hir.guards import GuardArena
from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    token_dag_from_source_bundle,
)
from alforce.parser import production_machine
from alforce.parser.guarded import parse_token_dag


_TESTS_INC = """\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#endif
      integer dim_len(NDIMS)
"""


def _measure_parse_work(source, header, monkeypatch):
    bundle = build_source_event_bundle(
        source,
        "example.F",
        lambda name, parent: name,
        lambda name: header,
        fixed_form=True,
    )
    dag = token_dag_from_source_bundle(bundle, fc="gfortran", fpp=True)
    assert not dag.diagnostics

    root_visits = 0
    and_calls = 0
    sat_calls = 0

    orig_reversed = reversed
    orig_and = GuardArena.and_
    orig_sat = GuardArena.satisfiable

    def counted_reversed(items):
        nonlocal root_visits
        for item in orig_reversed(items):
            if items is dag.items:
                root_visits += 1
            yield item

    def counted_and(self, *args, **kwargs):
        nonlocal and_calls
        and_calls += 1
        return orig_and(self, *args, **kwargs)

    def counted_sat(self, *args, **kwargs):
        nonlocal sat_calls
        sat_calls += 1
        return orig_sat(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(production_machine, "reversed", counted_reversed, raising=False)
        patch.setattr(GuardArena, "and_", counted_and)
        patch.setattr(GuardArena, "satisfiable", counted_sat)
        program = parse_token_dag(dag, source_path="example.F", free_format=False)

    return program, root_visits, and_calls, sat_calls


def test_single_arm_ifdef_does_not_rescan_whole_dag_per_unit(monkeypatch):
    def build_source(count):
        return "".join(
            f"      subroutine s{i}(x)\n"
            "      implicit none\n"
            "      integer x\n"
            "      x = 0\n"
            "#ifdef OPT_A\n"
            "      x = 1\n"
            "#endif\n"
            "      end\n"
            for i in range(count)
        )

    prog_s, visits_s, and_s, sat_s = _measure_parse_work(build_source(2), "", monkeypatch)
    prog_l, visits_l, and_l, sat_l = _measure_parse_work(build_source(4), "", monkeypatch)
    assert len(prog_s.items) == 2
    assert len(prog_l.items) == 4
    # Doubling procedures must not quadruple DAG root rescans (O(N^2)).
    assert visits_l <= 3 * visits_s, f"quadratic DAG root rescan: {visits_s} -> {visits_l}"
    # Guard/SAT work must also scale linearly, not quadratically via file-wide candidate sweeps.
    prog_x, _, and_x, sat_x = _measure_parse_work(build_source(8), "", monkeypatch)
    assert len(prog_x.items) == 8
    assert and_x <= 6 * and_s, f"quadratic GuardArena.and_ calls: {and_s} -> {and_x}"
    assert sat_x <= 6 * sat_s, f"quadratic GuardArena.satisfiable calls: {sat_s} -> {sat_x}"


def test_single_arm_if_in_elseif_chain_with_guarded_include_scales_linearly(monkeypatch):
    def build_source(count):
        return "".join(
            f"      subroutine internal_min_{i}(tp, val)\n"
            "      implicit none\n"
            "      integer tp, val\n"
            '#include "tests.inc"\n'
            "      if (tp .eq. 1) then\n"
            "         val = 0\n"
            "      else if (tp .eq. 2) then\n"
            "#if NF_INT1_IS_C_SIGNED_CHAR\n"
            "         val = -128\n"
            "#endif\n"
            "#if NF_INT1_IS_C_SHORT\n"
            "         val = -32768\n"
            "#endif\n"
            "      else\n"
            "         stop 2\n"
            "      end if\n"
            "      end\n"
            for i in range(count)
        )

    prog_2, visits_2, and_2, sat_2 = _measure_parse_work(
        build_source(2), _TESTS_INC, monkeypatch
    )
    prog_4, visits_4, _, _ = _measure_parse_work(
        build_source(4), _TESTS_INC, monkeypatch
    )
    prog_8, _, and_8, sat_8 = _measure_parse_work(
        build_source(8), _TESTS_INC, monkeypatch
    )
    assert len(prog_2.items) == 2
    assert len(prog_4.items) == 4
    assert len(prog_8.items) == 8
    # 2x input must not trigger 4x root rescans.
    assert visits_4 <= 3 * visits_2, f"quadratic DAG root rescan: {visits_2} -> {visits_4}"
    # 4x input must scale linearly (~4x), not quadratically (~12-13x).
    assert and_8 <= 6 * and_2, f"quadratic GuardArena.and_ calls: {and_2} -> {and_8}"
    assert sat_8 <= 6 * sat_2, f"quadratic GuardArena.satisfiable calls: {sat_2} -> {sat_8}"
