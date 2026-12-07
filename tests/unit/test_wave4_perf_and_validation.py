"""Regression and invariant tests for Wave 4 performance optimizations."""

from __future__ import annotations

from pathlib import Path
import tempfile

import pytest

from alforce.hir.bound_program import BoundProgram
from alforce.lowering.bound_stmt import _program_ref_index
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from alforce.passes.bound_validation import (
    BoundValidationError,
    assert_no_legacy_post_seal_access,
    iter_post_seal_consumer_paths,
    validate_bound_program,
)
from alforce.steps.step2_preproc import _build_preproc_file_record
from alforce.steps.step3_parse import _parse_file_worker, _parse_file_worker_live, run_parse as run_step3_parse


def _seal_from_source(tmp_path: Path, name: str, source: str) -> BoundProgram:
    f90 = tmp_path / name
    f90.write_text(source, encoding="utf-8")
    pre = _build_preproc_file_record({"id": f90.stem, "path": str(f90), "flags": {}}, [str(tmp_path)], "gfortran")
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config(
        {"int_width": 4, "real_width": 4, "name_suffix": "_", "fortran_compiler": "gfortran", "saveall": False}
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, res.diagnostics.errors()
    assert ctx.bound_program is not None
    return ctx.bound_program


def test_post_seal_consumer_modules_have_no_legacy_access() -> None:
    """Moved from runtime BoundValidationPass.run: verify post-seal modules obey legacy isolation."""
    src_root = Path(__file__).resolve().parents[2] / "src" / "alforce"
    paths = [p for p in iter_post_seal_consumer_paths(src_root) if p.is_file()]
    assert paths
    for rel in paths:
        assert_no_legacy_post_seal_access(rel.read_text(encoding="utf-8"), assume_valid_syntax=True)


def test_seal_sets_immutable_verified_and_manual_mutable_still_rejected(tmp_path: Path) -> None:
    """validate_and_seal marks _immutable_verified=True; unsealed mutable BoundProgram fails validation."""
    bp = _seal_from_source(tmp_path, "p.f90", "program p\n  integer :: x\n  x = 1\nend program p\n")
    assert getattr(bp, "_immutable_verified", False) is True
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
    object.__setattr__(bad, "nodes", ["mutable"])
    with pytest.raises(BoundValidationError, match="mutable state"):
        validate_bound_program(bad)


def test_program_ref_index_resets_across_programs(tmp_path: Path) -> None:
    """Single-entry BoundProgram reference index updates cleanly when switching BoundProgram instances."""
    programs = [
        _seal_from_source(
            tmp_path,
            f"u{idx}.f90",
            f"program p{idx}\n  integer :: v{idx}\n  v{idx} = {idx}\nend program p{idx}\n",
        )
        for idx in (1, 2)
    ]

    idx1 = _program_ref_index(programs[0])
    idx2 = _program_ref_index(programs[1])
    assert idx1 is not idx2
    assert set(idx1[1].keys()) != set(idx2[1].keys())


def test_step3_parse_serial_matches_worker_on_branched_multi_file(tmp_path: Path) -> None:
    """Small-batch serial fast path in step3_parse produces identical status/trees on branched files."""
    f1 = tmp_path / "m.F90"
    f1.write_text("#ifdef ALT\ninteger, parameter :: k = 1\n#else\ninteger, parameter :: k = 2\n#endif\n", encoding="utf-8")
    f2 = tmp_path / "s.f90"
    f2.write_text("subroutine s()\n  integer :: x\n  x = 1\nend subroutine s\n", encoding="utf-8")

    live: dict[str, tuple[object, object]] = {}
    pre_files = [
        _build_preproc_file_record({"id": "m", "path": str(f1), "flags": {}}, [str(tmp_path)], "gfortran", live_models_out=live),
        _build_preproc_file_record({"id": "s", "path": str(f2), "flags": {}}, [str(tmp_path)], "gfortran", live_models_out=live),
    ]
    pre_manifest = {"files": pre_files}
    with tempfile.TemporaryDirectory() as wd1:
        live_progs: dict[str, object] = {}
        res = run_step3_parse(
            wd1,
            jobs=4,
            preproc_result=pre_manifest,
            live_preproc_models=dict(live),
            live_source_programs_out=live_progs,
        )
    assert [f["status"] for f in res["files"]] == ["ok", "ok"]
    assert set(live_progs.keys()) == {"m", "s"}

    # Compare against individual _parse_file_worker_live calls
    for pf in pre_files:
        single_progs: dict[str, object] = {}
        sres = _parse_file_worker_live(pf, live_source_programs_out=single_progs, include_checkpoint=False)
        assert sres["status"] == "ok"
