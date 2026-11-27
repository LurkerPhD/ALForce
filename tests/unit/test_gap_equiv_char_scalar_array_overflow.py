"""Regression: EQUIVALENCE group anchored by a CHARACTER scalar with a
LARGER CHARACTER-array alias must allocate a shared byte buffer spanning
the whole component — never bind the array view / offset members past the
scalar's own bytes.

Source: benchmarks/NASTRAN-95/source/mis/na12if.f
  CHARACTER*12   TEMP,  NEXT
  CHARACTER*1    T(24)
  EQUIVALENCE    (TEMP,T(1)), (NEXT,T(13))
"""

from __future__ import annotations

from pathlib import Path

from conftest import equiv_ref_names

from src.cpp_ir.cpp_types import CppTemplateType
from src.cpp_ir.nodes import CppVarDecl
from src.hir.semantic_plans import StaticByteExtent
from src.hir.semantic_values import StorageKind
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _compile_na12if(tmp_path: Path):
    src = tmp_path / "na12if.f"
    src.write_text(
        """\
      subroutine p()
      character*12 temp, next
      character*1 t(24)
      equivalence (temp, t(1)), (next, t(13))
      t(24) = 'x'
      next = 'abcdefghijkl'
      end
""",
        encoding="utf-8",
    )
    pre = _build_preproc_file_record(
        {"id": "na12if", "path": str(src), "flags": {}},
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


class TestEquivCharScalarArrayOverflow:
    def test_shared_buffer_allocated(self, tmp_path: Path) -> None:
        """The 24-byte component must allocate a >= 24B shared _f2c_equiv_* buffer."""
        bp, decls = _compile_na12if(tmp_path)
        eq_plans = [sp for sp in bp.storage if sp.storage_id.kind is StorageKind.EQUIVALENCE]
        assert len(eq_plans) == 1
        sz = eq_plans[0].byte_size.cases[0].value
        assert isinstance(sz, StaticByteExtent) and sz.byte_count >= 24

        bufs = [
            d for d in decls
            if isinstance(d, CppVarDecl)
            and d.name.startswith("_f2c_equiv_")
            and isinstance(d.type, CppTemplateType)
        ]
        assert bufs, (
            "CHARACTER scalar + larger CHARACTER-array alias must allocate "
            "a shared _f2c_equiv_* buffer (na12if: TEMP + T(24) needs 24B)"
        )

    def test_array_view_not_bound_to_scalar_address(self, tmp_path: Path) -> None:
        """T(24) must bind into the shared buffer, never &temp."""
        _bp, decls = _compile_na12if(tmp_path)
        decl_t = next(d for d in decls if isinstance(d, CppVarDecl) and d.name == "t")
        refs = equiv_ref_names(decl_t.init_expr)
        rendered = decl_t.init_expr.render() if decl_t.init_expr is not None else (decl_t.ref_init or "")
        assert "temp" not in refs and "temp" not in rendered, f"array view must not bind to scalar storage: {rendered}"
        assert "_f2c_equiv_" in rendered, f"array view must bind into shared buffer: {rendered}"

    def test_offset_member_not_past_buffer(self, tmp_path: Path) -> None:
        """NEXT (T(13..24), byte offset 12) must bind inside the shared buffer."""
        bp, decls = _compile_na12if(tmp_path)
        eq_plan = next(sp for sp in bp.storage if sp.storage_id.kind is StorageKind.EQUIVALENCE)
        offsets = {
            bp.single_name_for(m.entity).emitted_name: m.byte_offset.cases[0].value
            for m in eq_plan.members
        }
        assert offsets["next"] == 12
        decl_next = next(d for d in decls if isinstance(d, CppVarDecl) and d.name == "next")
        rendered = decl_next.init_expr.render() if decl_next.init_expr is not None else (decl_next.ref_init or "")
        assert "_f2c_equiv_" in rendered, f"offset member must bind into shared buffer, got: {rendered}"
        assert "temp" not in rendered, rendered
