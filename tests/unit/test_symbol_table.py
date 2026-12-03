"""
Unit tests for Path A scoped name resolution and unit-scope isolation.

Replaces the legacy ``ScopedSymbolTable`` tests with direct verification of
Path A's ``SemanticBuilder`` + ``ScopeCollectPass`` / ``DeclarationCollectPass`` /
``AssociationClosurePass`` / ``SemanticSolvePass`` and sealed ``BoundProgram``
across unit scopes, ``COMMON`` blocks, host/local shadowing, and ``USE`` imports.
"""

from __future__ import annotations

from pathlib import Path

from src.hir.semantic_plans import NoShape, ShapeSpec, StoragePlan
from src.hir.semantic_values import EntityKind, StorageKind
from src.passes.association_closure import AssociationClosurePass
from src.passes.ast_to_hir import FortranASTToHIRPass
from src.passes.declaration_collect import DeclarationCollectPass
from src.passes.infrastructure import PassContext, PassPipeline
from src.passes.pipeline_def import create_full_pipeline
from src.passes.scope_collect import ScopeCollectPass
from src.passes.source_validation import SourceValidationPass
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _run_collection(tmp_path: Path, files_code: list[tuple[str, str]]) -> PassContext:
    parsed_files = []
    for fname, code in files_code:
        fpath = tmp_path / fname
        fpath.write_text(code, encoding="utf-8")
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
    res = PassPipeline([
        FortranASTToHIRPass(),
        SourceValidationPass(),
        ScopeCollectPass(),
        DeclarationCollectPass(),
        AssociationClosurePass(),
    ]).run(ctx, {"step": "parse", "files": parsed_files})
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    return ctx


def _run_full(tmp_path: Path, files_code: list[tuple[str, str]]) -> PassContext:
    parsed_files = []
    for fname, code in files_code:
        fpath = tmp_path / fname
        fpath.write_text(code, encoding="utf-8")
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
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed_files}, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    return ctx


class TestScopedResolutionBasics:
    def test_missing_name_is_unresolved_in_scope(self, tmp_path: Path):
        ctx = _run_collection(tmp_path, [("sub.f90", "subroutine sub()\n  integer :: x\nend subroutine sub\n")])
        builder = ctx.semantic_builder
        assert builder is not None
        arena = builder.guard_arena()
        true_g = arena.true()
        unit = builder.units()[0]

        found = builder.resolve_name_in_scope(unit.unit_scope, "x", true_g)
        assert len(found.cases) == 1
        missing = builder.resolve_name_in_scope(unit.unit_scope, "nope", true_g)
        assert not missing.cases
        assert missing.unresolved_guard == true_g


class TestScopeIsolation:
    def test_scalar_dummy_not_polluted_by_other_unit_array(self, tmp_path: Path):
        code = (
            "subroutine top(n)\n"
            "  integer :: n\n"
            "  n = 1\n"
            "end subroutine top\n\n"
            "subroutine polluter()\n"
            "  integer :: n(7)\n"
            "  n = 2\n"
            "end subroutine polluter\n"
        )
        ctx = _run_full(tmp_path, [("iso.f90", code)])
        bp = ctx.bound_program
        assert bp is not None

        n_entities = [
            ent
            for ent in bp.entities
            if ent.entity_id.kind is EntityKind.DATA
            and any(np.emitted_name == "n" for np in bp.names_for(ent.entity_id))
        ]
        assert len(n_entities) == 2
        shapes = sorted(
            "scalar" if isinstance(ent.declarations[0].shape.cases[0].value, NoShape) else "array"
            for ent in n_entities
        )
        assert shapes == ["array", "scalar"]

    def test_common_entity_does_not_leak_to_unrelated_unit(self, tmp_path: Path):
        code = (
            "      subroutine sub1()\n"
            "      integer cb_x\n"
            "      common /blk/ cb_x\n"
            "      cb_x = 42\n"
            "      end\n\n"
            "      subroutine sub2()\n"
            "      end\n"
        )
        ctx = _run_collection(tmp_path, [("cmn.f", code)])
        builder = ctx.semantic_builder
        assert builder is not None
        arena = builder.guard_arena()
        true_g = arena.true()
        units = {u.name.lower(): u for u in builder.units()}

        res1 = builder.resolve_name_in_scope(units["sub1"].unit_scope, "cb_x", true_g)
        res2 = builder.resolve_name_in_scope(units["sub2"].unit_scope, "cb_x", true_g)
        assert len(res1.cases) == 1
        assert not res2.cases

    def test_unit_local_shadows_module_and_use_entity(self, tmp_path: Path):
        code = (
            "module m\n"
            "  implicit none\n"
            "  integer :: x\n"
            "contains\n"
            "  subroutine sub()\n"
            "    integer :: x(4)\n"
            "    x = 3\n"
            "  end subroutine sub\n"
            "end module m\n"
        )
        ctx = _run_full(tmp_path, [("shadow.f90", code)])
        bp = ctx.bound_program
        assert bp is not None
        x_entities = [
            ent
            for ent in bp.entities
            if ent.entity_id.kind is EntityKind.DATA
            and any(np.emitted_name == "x" for np in bp.names_for(ent.entity_id))
        ]
        assert len(x_entities) == 2
        by_shape = {
            isinstance(ent.declarations[0].shape.cases[0].value, ShapeSpec): ent
            for ent in x_entities
        }
        assert True in by_shape and False in by_shape
        mod_ent = by_shape[False]
        local_ent = by_shape[True]
        mod_storage = bp.storage_plan(mod_ent.declarations[0].storage.cases[0].value)
        local_storage = bp.storage_plan(local_ent.declarations[0].storage.cases[0].value)
        assert isinstance(mod_storage, StoragePlan)
        assert mod_storage.storage_id.kind is StorageKind.MODULE
        assert isinstance(local_storage, StoragePlan)
        assert local_storage.storage_id.kind is StorageKind.LOCAL

    def test_use_only_rename_resolves_only_selected_alias(self, tmp_path: Path):
        code = (
            "module m\n"
            "  integer :: x = 1, hidden = 2\n"
            "end module m\n\n"
            "subroutine user()\n"
            "  use m, only: y => x\n"
            "  implicit none\n"
            "  print *, y\n"
            "end subroutine user\n"
        )
        ctx = _run_collection(tmp_path, [("use_only.f90", code)])
        builder = ctx.semantic_builder
        assert builder is not None
        arena = builder.guard_arena()
        true_g = arena.true()
        units = {u.name.lower(): u for u in builder.units()}

        assert len(builder.resolve_name_in_scope(units["user"].unit_scope, "y", true_g).cases) == 1
        assert not builder.resolve_name_in_scope(units["user"].unit_scope, "x", true_g).cases
        assert not builder.resolve_name_in_scope(units["user"].unit_scope, "hidden", true_g).cases
