"""Regression: EQUIVALENCE with a scalar primary and a LARGER array alias
must redirect the group to a shared byte buffer — never bind the array
view to the scalar's 4-byte address.

Source: benchmarks/NASTRAN-95/source/mis/ffread.f
  INTEGER A1, A(94)
  EQUIVALENCE (A1, A(1))
"""

from __future__ import annotations

from pathlib import Path

from conftest import equiv_ref_names

from src.cpp_ir.nodes import CppVarDecl
from src.hir.semantic_plans import StaticByteExtent
from src.hir.semantic_values import StorageKind
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _compile_ffread(tmp_path: Path):
    src = tmp_path / "ffread.f"
    src.write_text(
        """\
      subroutine p()
      integer a1, a(94)
      equivalence (a1, a(1))
      a(94) = 7
      end
""",
        encoding="utf-8",
    )
    pre = _build_preproc_file_record(
        {"id": "ffread", "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, res.diagnostics.errors()
    fn = ctx._cpp_units[0].extern_c_blocks[0].functions[0]
    return ctx.bound_program, [*fn.early_decls, *fn.body]


class TestEquivScalarPrimaryArrayAlias:
    def test_shared_buffer_allocated(self, tmp_path: Path) -> None:
        """The group must allocate a shared >= 376B _f2c_equiv_* buffer."""
        bp, decls = _compile_ffread(tmp_path)
        eq_plan = next(sp for sp in bp.storage if sp.storage_id.kind is StorageKind.EQUIVALENCE)
        sz = eq_plan.byte_size.cases[0].value
        assert isinstance(sz, StaticByteExtent) and sz.byte_count >= 94 * 4

        bufs = [
            d.name for d in decls
            if isinstance(d, CppVarDecl) and d.name.startswith("_f2c_equiv_")
        ]
        assert bufs, (
            "scalar primary + larger array alias must allocate a shared "
            "_f2c_equiv_* buffer"
        )

    def test_array_view_not_bound_to_scalar_address(self, tmp_path: Path) -> None:
        """A(94) must bind into _f2c_equiv_*, never &a1."""
        _bp, decls = _compile_ffread(tmp_path)
        decl_a = next(d for d in decls if isinstance(d, CppVarDecl) and d.name == "a")
        refs = equiv_ref_names(decl_a.init_expr)
        rendered = decl_a.init_expr.render() if decl_a.init_expr is not None else (decl_a.ref_init or "")
        assert "a1" not in refs and "&a1" not in rendered, f"array view must not bind to scalar storage: {rendered}"
        assert "_f2c_equiv_" in rendered, f"array view must bind into shared buffer: {rendered}"
