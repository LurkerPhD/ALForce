"""A dummy argument's identity comes from its own unit scope, not another file's same-named procedure.

When ``caller`` declares an INTEGER dummy ``LDE`` while another file defines
``LOGICAL FUNCTION LDE``, ``caller`` must treat ``LDE`` as its own DATA dummy,
must NOT pull ``lde_def.h`` into ``caller.cpp``'s includes, and must still include
real callee headers such as ``xerbla.h``.
"""

from __future__ import annotations

from pathlib import Path

from src.hir.semantic_values import EntityKind, FileID, GuardID
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _run_three_files(tmp_path: Path) -> tuple[PassContext, dict[str, Path]]:
    caller = tmp_path / "caller.f"
    caller.write_text(
        "      subroutine caller(lde)\n"
        "      integer lde\n"
        "      external xerbla\n"
        "      call xerbla('X', lde)\n"
        "      end\n",
        encoding="utf-8",
    )
    lde_def = tmp_path / "lde_def.f"
    lde_def.write_text(
        "      logical function lde()\n"
        "      lde = .true.\n"
        "      end\n",
        encoding="utf-8",
    )
    xerbla = tmp_path / "xerbla.f"
    xerbla.write_text(
        "      subroutine xerbla(srname, info)\n"
        "      character*(*) srname\n"
        "      integer info\n"
        "      end\n",
        encoding="utf-8",
    )
    files = []
    for path in (caller, lde_def, xerbla):
        preproc = _build_preproc_file_record(
            {"id": path.stem, "path": str(path), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        files.append(parsed)
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": files}, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    return ctx, {"caller": caller, "lde_def": lde_def, "xerbla": xerbla}


def test_dummy_lde_is_isolated_from_external_function_lde(tmp_path: Path) -> None:
    ctx, paths = _run_three_files(tmp_path)
    bp = ctx.bound_program
    assert bp is not None

    caller_fid = FileID((str(paths["caller"]),))
    lde_def_fid = FileID((str(paths["lde_def"]),))
    xerbla_fid = FileID((str(paths["xerbla"]),))

    caller_export = next(exp for _, exp in bp.exports if exp.owner.file_id == caller_fid)
    assert xerbla_fid in caller_export.header_dependencies
    assert lde_def_fid not in caller_export.header_dependencies

    caller_cpp = ctx._emitted[str(paths["caller"])]["cpp"]
    assert '#include "xerbla.h"' in caller_cpp
    assert '#include "lde_def.h"' not in caller_cpp

    caller_lde_entities = [
        ent
        for ent in bp.entities
        if ent.entity_id.scope.file_id == caller_fid
        and any(np.emitted_name == "lde" for np in bp.names_for(ent.entity_id))
    ]
    assert len(caller_lde_entities) == 1
    role = caller_lde_entities[0].declarations[0].role.cases[0].value
    assert caller_lde_entities[0].entity_id.kind is EntityKind.DATA
    assert role.dummy is True
    assert role.external is False


def test_semantic_builder_scope_lookup_separates_dummy_from_other_unit_procedure(tmp_path: Path) -> None:
    from src.passes.association_closure import AssociationClosurePass
    from src.passes.ast_to_hir import FortranASTToHIRPass
    from src.passes.declaration_collect import DeclarationCollectPass
    from src.passes.implicit_entity import ImplicitEntityPass
    from src.passes.infrastructure import PassPipeline
    from src.passes.scope_collect import ScopeCollectPass
    from src.passes.source_validation import SourceValidationPass

    caller = tmp_path / "caller.f"
    caller.write_text("      subroutine caller(lde)\n      integer lde\n      end\n", encoding="utf-8")
    lde_def = tmp_path / "lde_def.f"
    lde_def.write_text("      logical function lde()\n      lde = .true.\n      end\n", encoding="utf-8")
    other = tmp_path / "other.f"
    other.write_text("      subroutine other()\n      end\n", encoding="utf-8")

    files = []
    for path in (caller, lde_def, other):
        preproc = _build_preproc_file_record(
            {"id": path.stem, "path": str(path), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        files.append(parsed)

    ctx = PassContext.from_config({"int_width": 4, "real_width": 4, "name_suffix": "_"})
    res = PassPipeline([
        FortranASTToHIRPass(),
        SourceValidationPass(),
        ScopeCollectPass(),
        DeclarationCollectPass(),
        AssociationClosurePass(),
        ImplicitEntityPass(),
    ]).run(ctx, {"step": "parse", "files": files})
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    builder = ctx.semantic_builder
    assert builder is not None
    arena = builder.guard_arena()
    true_g: GuardID = arena.true()

    units = {u.name.lower(): u for u in builder.units()}
    caller_res = builder.resolve_name_in_scope(units["caller"].unit_scope, "lde", true_g)
    assert len(caller_res.cases) == 1
    assert caller_res.cases[0].entity_id.scope == units["caller"].unit_scope
    assert caller_res.cases[0].entity_id.kind is EntityKind.DATA

    other_res = builder.resolve_name_in_scope(units["other"].unit_scope, "lde", true_g)
    assert not other_res.cases
    assert builder.resolve_procedure_unit(units["other"].unit_scope, "lde").unit_scope == units["lde"].unit_scope
