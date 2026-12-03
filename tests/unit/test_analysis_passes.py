"""
Unit tests for Path A semantic planning and cross-file analysis contracts:
call arity checking, array-result protocol classification, call-plan inventory,
per-(file, unit) format label isolation, and cross-file ExportPlan mapping.
"""

from __future__ import annotations

from pathlib import Path

from src.hir.semantic_plans import (
    BoundProcedureTarget,
    CallPlan,
    ExternalContract,
    IOPlan,
    LabelFormat,
    ProcedurePlan,
    ResultKind,
    ResultProtocol,
)
from src.hir.semantic_values import FileID
from src.passes.infrastructure import PassContext, PassResult
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _run_sources(
    tmp_path: Path,
    sources: list[tuple[str, str]],
    *,
    fail_fast: bool = False,
) -> tuple[PassContext, PassResult, dict[str, Path]]:
    parsed_files = []
    path_map: dict[str, Path] = {}
    for fname, code in sources:
        fpath = tmp_path / fname
        fpath.write_text(code, encoding="utf-8")
        path_map[fname] = fpath
        preproc = _build_preproc_file_record(
            {"id": fpath.stem, "path": str(fpath), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        parsed_files.append(parsed)
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed_files}, fail_fast=fail_fast)
    return ctx, res, path_map


class TestCallArityDiagnostics:
    def test_excess_args_rejects_with_conflict(self, tmp_path: Path):
        code = (
            "subroutine callee(x)\n"
            "  integer :: x\n"
            "  x = 1\n"
            "end subroutine callee\n\n"
            "subroutine caller()\n"
            "  integer :: a, b, c\n"
            "  a = 1; b = 2; c = 3\n"
            "  call callee(a, b, c)\n"
            "end subroutine caller\n"
        )
        _ctx, result, _ = _run_sources(tmp_path, [("excess.f90", code)])
        assert not result.ok
        msgs = [f"{d.code}:{d.message}" for d in result.diagnostics.errors()]
        assert any("E_CONFLICT" in m and "too many actual arguments" in m for m in msgs)

    def test_exact_args_succeeds(self, tmp_path: Path):
        code = (
            "subroutine callee(x)\n"
            "  integer :: x\n"
            "  x = 1\n"
            "end subroutine callee\n\n"
            "subroutine caller()\n"
            "  integer :: a\n"
            "  a = 0\n"
            "  call callee(a)\n"
            "end subroutine caller\n"
        )
        _ctx, result, _ = _run_sources(tmp_path, [("exact.f90", code)])
        assert result.ok, [d.message for d in result.diagnostics.errors()]

    def test_missing_required_arg_rejects_with_conflict(self, tmp_path: Path):
        code = (
            "subroutine callee(x, y)\n"
            "  integer :: x, y\n"
            "  x = y\n"
            "end subroutine callee\n\n"
            "subroutine caller()\n"
            "  integer :: a\n"
            "  a = 1\n"
            "  call callee(a)\n"
            "end subroutine caller\n"
        )
        _ctx, result, _ = _run_sources(tmp_path, [("missing.f90", code)])
        assert not result.ok
        msgs = [f"{d.code}:{d.message}" for d in result.diagnostics.errors()]
        assert any("E_CONFLICT" in m and "missing" in m.lower() for m in msgs)

    def test_unknown_external_callee_no_arity_error(self, tmp_path: Path):
        code = (
            "subroutine caller()\n"
            "  external external_routine\n"
            "  integer :: a, b, c, d, e\n"
            "  a = 1; b = 2; c = 3; d = 4; e = 5\n"
            "  call external_routine(a, b, c, d, e)\n"
            "end subroutine caller\n"
        )
        _ctx, result, _ = _run_sources(tmp_path, [("ext.f90", code)])
        assert result.ok, [d.message for d in result.diagnostics.errors()]

    def test_optional_params_not_required(self, tmp_path: Path):
        code = (
            "module m\n"
            "contains\n"
            "  subroutine callee(x, y)\n"
            "    integer :: x\n"
            "    integer, optional :: y\n"
            "    if (present(y)) x = y\n"
            "  end subroutine callee\n"
            "end module m\n\n"
            "program caller\n"
            "  use m\n"
            "  integer :: a\n"
            "  a = 1\n"
            "  call callee(a)\n"
            "end program caller\n"
        )
        _ctx, result, _ = _run_sources(tmp_path, [("opt.f90", code)])
        assert result.ok, [d.message for d in result.diagnostics.errors()]


class TestArrayResultPlan:
    def test_detects_array_result_and_scalar_result(self, tmp_path: Path):
        code = (
            "function arr_fn() result(res)\n"
            "  integer :: res(10)\n"
            "  res = 1\n"
            "end function arr_fn\n\n"
            "function scalar_fn() result(res)\n"
            "  integer :: res\n"
            "  res = 1\n"
            "end function scalar_fn\n"
        )
        ctx, result, _ = _run_sources(tmp_path, [("results.f90", code)])
        assert result.ok, [d.message for d in result.diagnostics.errors()]
        assert ctx.bound_program is not None
        procs = {
            p.fixed_abi_name: p
            for _, p in ctx.bound_program.operations
            if isinstance(p, ProcedurePlan)
        }
        assert any(
            isinstance(c.value, ResultProtocol) and c.value.kind is ResultKind.ARRAY_BUFFER
            for c in procs["arr_fn_"].result.cases
        )
        assert any(
            isinstance(c.value, ResultProtocol) and c.value.kind is ResultKind.VALUE
            for c in procs["scalar_fn_"].result.cases
        )


class TestCallPlanInventory:
    def test_collects_call_plans_including_nested_bodies(self, tmp_path: Path):
        code = (
            "subroutine caller(c)\n"
            "  logical :: c\n"
            "  integer :: a, b, d\n"
            "  external sub, other, nested\n"
            "  a = 1; b = 2; d = 3\n"
            "  call sub(a, b)\n"
            "  call sub(a, b, d)\n"
            "  call other(a)\n"
            "  if (c) then\n"
            "    call nested(a, b)\n"
            "  end if\n"
            "end subroutine caller\n"
        )
        ctx, result, _ = _run_sources(tmp_path, [("calls.f90", code)])
        assert result.ok, [d.message for d in result.diagnostics.errors()]
        assert ctx.bound_program is not None
        call_plans = [p for _, p in ctx.bound_program.operations if isinstance(p, CallPlan)]
        slot_counts: dict[str, list[int]] = {}
        for cp in call_plans:
            for vc in cp.variant.cases:
                t = vc.value.target
                if isinstance(t, ExternalContract):
                    name = t.fixed_abi_name.rstrip("_").lower()
                elif isinstance(t, BoundProcedureTarget):
                    name = t.procedure_plan.fixed_abi_name.rstrip("_").lower()
                else:
                    name = ""
                if name:
                    slot_counts.setdefault(name, []).append(len(cp.argument_slots))
        assert max(slot_counts["sub"]) == 3
        assert slot_counts["other"] == [1]
        assert slot_counts["nested"] == [2]


class TestFormatLabelIsolation:
    @staticmethod
    def _run_to_operation_plan(tmp_path: Path, sources: list[tuple[str, str]]) -> tuple[PassContext, dict[str, Path]]:
        parsed_files = []
        path_map: dict[str, Path] = {}
        for fname, code in sources:
            fpath = tmp_path / fname
            fpath.write_text(code, encoding="utf-8")
            path_map[fname] = fpath
            preproc = _build_preproc_file_record(
                {"id": fpath.stem, "path": str(fpath), "flags": {}},
                [str(tmp_path)],
                "gfortran",
            )
            parsed = _parse_file_worker(preproc)
            assert parsed["status"] == "ok", parsed.get("errors")
            parsed_files.append(parsed)
        ctx = PassContext.from_config({
            "int_width": 4, "real_width": 4, "name_suffix": "_",
            "fortran_compiler": "gfortran", "saveall": False,
        })
        pipeline = create_full_pipeline()
        pipeline.stop_after = "operation-plan"
        res = pipeline.run(ctx, {"step": "parse", "files": parsed_files}, fail_fast=False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        return ctx, path_map

    def test_collects_format_labels_per_unit(self, tmp_path: Path):
        code = (
            "      subroutine unit_a()\n"
            "      integer :: i\n"
            "      i = 1\n"
            "      write(6, 100) i\n"
            " 100  format(I5)\n"
            "      end\n"
        )
        ctx, _ = self._run_to_operation_plan(tmp_path, [("fa.f", code)])
        builder = ctx.semantic_builder
        assert builder is not None
        unit = builder.units()[0]
        fmt_recs = builder.format_records_for_scope(unit.unit_scope)
        assert len(fmt_recs) == 1
        assert fmt_recs[0].label == 100
        assert fmt_recs[0].format_string == "(I5)"
        io_plans = [p for p in ctx.operation_plan_index.values() if isinstance(p, IOPlan)]
        assert any(
            isinstance(fc.value, LabelFormat) and fc.value.label.scope == unit.unit_scope
            for io in io_plans
            for fc in io.format_source.cases
        )

    def test_same_named_unit_in_another_file_does_not_overwrite(self, tmp_path: Path):
        fa_code = (
            "      subroutine chk1()\n"
            "      character*10 s\n"
            "      s = 'a'\n"
            "      write(6, 9999) s\n"
            " 9999 format(A10)\n"
            "      end\n"
        )
        fb_code = (
            "      subroutine chk1()\n"
            "      character*11 s\n"
            "      s = 'b'\n"
            "      write(6, 9999) s\n"
            " 9999 format(A11)\n"
            "      end\n"
        )
        ctx, paths = self._run_to_operation_plan(tmp_path, [("fa.f", fa_code), ("fb.f", fb_code)])
        builder = ctx.semantic_builder
        assert builder is not None
        by_file = {u.unit_scope.file_id.key[0]: u for u in builder.units()}
        fa_fmts = builder.format_records_for_scope(by_file[str(paths["fa.f"])].unit_scope)
        fb_fmts = builder.format_records_for_scope(by_file[str(paths["fb.f"])].unit_scope)
        assert [(r.label, r.format_string) for r in fa_fmts] == [(9999, "(A10)")]
        assert [(r.label, r.format_string) for r in fb_fmts] == [(9999, "(A11)")]


class TestCrossFileExportPlans:
    def test_maps_procedures_and_header_dependencies_across_files(self, tmp_path: Path):
        sub1 = (
            "      subroutine sub1(x)\n"
            "      integer x\n"
            "      x = 1\n"
            "      end\n"
        )
        sub2 = (
            "      subroutine sub2(y)\n"
            "      integer y\n"
            "      y = 2\n"
            "      end\n"
        )
        caller = (
            "      program main\n"
            "      integer a, b\n"
            "      call sub1(a)\n"
            "      call sub2(b)\n"
            "      end\n"
        )
        ctx, result, paths = _run_sources(
            tmp_path,
            [("sub1.f", sub1), ("sub2.f", sub2), ("main.f", caller)],
        )
        assert result.ok, [d.message for d in result.diagnostics.errors()]
        bp = ctx.bound_program
        assert bp is not None
        procs = {
            p.fixed_abi_name: p
            for _, p in bp.operations
            if isinstance(p, ProcedurePlan)
        }
        assert {"sub1_", "sub2_"} <= set(procs)
        main_cpp = ctx._emitted[str(paths["main.f"])]["cpp"]
        assert '#include "sub1.h"' in main_cpp
        assert '#include "sub2.h"' in main_cpp
        main_file_ids = {
            exp.owner.file_id: exp
            for _, exp in bp.exports
        }
        main_fid = FileID((str(paths["main.f"]),))
        assert main_fid in main_file_ids
        dep_keys = {dep.key for dep in main_file_ids[main_fid].header_dependencies}
        assert (str(paths["sub1.f"]),) in dep_keys
        assert (str(paths["sub2.f"]),) in dep_keys
