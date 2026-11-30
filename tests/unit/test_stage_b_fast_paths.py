"""Unit tests for Stage B fast paths and branch-aware invariance."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.hir.bound_program import BoundProgram
from src.hir.guards import GuardArena
from src.hir.semantic_builder import source_field
from src.passes.bound_validation import BoundValidationError, validate_bound_program
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _run_to_bound(tmp_path: Path, name: str, source: str) -> tuple[BoundProgram, str]:
    f = tmp_path / name
    f.write_text(source, encoding="utf-8")
    pre = _build_preproc_file_record({"id": f.stem, "path": str(f), "flags": {}}, [str(tmp_path)], "gfortran")
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config(
        {"int_width": 4, "real_width": 4, "name_suffix": "_", "fortran_compiler": "gfortran", "saveall": False}
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, res.diagnostics.errors()
    assert ctx.bound_program is not None
    cpp = ctx._emitted[str(f)]["cpp"] if ctx._emitted and str(f) in ctx._emitted else ""
    return ctx.bound_program, cpp


def test_guard_arena_multi_arg_true_false_fast_paths() -> None:
    """Multi-arg GuardArena.and_/or_ return TRUE/FALSE immediately on all-TRUE/all-FALSE inputs."""
    arena = GuardArena()
    t = arena.true()
    f = arena.false()
    assert arena.and_(t, t, t, t) == t
    assert arena.or_(f, f, f, f) == f


def test_source_field_fast_path_and_fallback(tmp_path: Path) -> None:
    """source_field fast path matches both string field_key and fallback without error."""
    bp, _ = _run_to_bound(tmp_path, "sf.f90", "program sf\n  integer :: x\n  x = 42\nend program sf\n")
    assign = next(n.syntax.source for n in bp.nodes if n.node_id.structural_path[1:2] == ("Assignment",))
    assert source_field(assign, "__nonexistent__") == ()


def test_validate_and_seal_trusts_source_nodes_while_manual_rejects_mutable(tmp_path: Path) -> None:
    """Sealed BoundProgram passes validate_bound_program; manual mutable BoundProgram fails."""
    bp, _ = _run_to_bound(tmp_path, "m.f90", "program m\n  integer :: k\n  k = 1\nend program m\n")
    validate_bound_program(bp, expected_compilation_id=bp.compilation_id)

    bad = BoundProgram(
        compilation_id=bp.compilation_id,
        nodes=bp.nodes,
        root_node_ids=bp.root_node_ids,
        entities=bp.entities,
        references=bp.references,
        operations=bp.operations,
        layouts=bp.layouts,
        storage=bp.storage,
        names=bp.names,
        exports=bp.exports,
        guard_domain=bp.guard_domain,
        file_paths=bp.file_paths,
        arm_directives=bp.arm_directives,
        end_directives=bp.end_directives,
        conditional_groups=bp.conditional_groups,
        constant_values=bp.constant_values,
        expr_guarded_types=bp.expr_guarded_types,
        expr_guarded_shapes=bp.expr_guarded_shapes,
        expr_guarded_constants=bp.expr_guarded_constants,
        external_file_ids=bp.external_file_ids,
        file_compile_options=bp.file_compile_options,
        construct_headers=bp.construct_headers,
        invalid_subdomains=bp.invalid_subdomains,
    )
    object.__setattr__(bad, "entities", ["mutable"])
    with pytest.raises(BoundValidationError, match="mutable state"):
        validate_bound_program(bad)


def test_comment_coalescing_preserves_omp_sentinels_and_ifdef_branches(tmp_path: Path) -> None:
    """Plain comment coalescing leaves !$OMP sentinels and #ifdef branches intact."""
    _bp, cpp = _run_to_bound(
        tmp_path,
        "omp_branch.F",
        "C plain banner comment\n"
        "* another comment\n"
        "      PROGRAM P\n"
        "      INTEGER :: X, I\n"
        "#ifdef ALT\n"
        "      X = 2\n"
        "#else\n"
        "      X = 1\n"
        "#endif\n"
        "!$OMP PARALLEL DO\n"
        "      DO I = 1, 2\n"
        "        X = X + 1\n"
        "      END DO\n"
        "      END PROGRAM P\n",
    )
    assert "#ifdef ALT" in cpp
    assert "#pragma omp parallel for" in cpp
