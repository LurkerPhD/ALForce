"""Regression: an EQUIVALENCE group whose members are TWO UNINDEXED arrays of
DIFFERENT element widths must allocate a shared byte buffer spanning the
widest member — even under SAVE (-fno-automatic).

Source: benchmarks/NASTRAN-95/source/mis/ofp.f
  CHARACTER*1 CFMT(300)   (300 bytes)
  INTEGER     FMT(300)    (300 * 4 = 1200 bytes)
  EQUIVALENCE (CFMT, FMT)
"""

from __future__ import annotations

from pathlib import Path

from conftest import equiv_ref_names

from src.cpp_ir.nodes import CppVarDecl
from src.hir.semantic_plans import StaticByteExtent, StorageLifetime
from src.hir.semantic_values import StorageKind
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _compile_ofp(tmp_path: Path):
    src = tmp_path / "ofp.f"
    src.write_text(
        """\
      subroutine p()
      character*1 cfmt(300)
      integer fmt(300)
      equivalence (cfmt, fmt)
      fmt(300) = 1
      end
""",
        encoding="utf-8",
    )
    pre = _build_preproc_file_record(
        {"id": "ofp", "path": str(src), "flags": {}},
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
        "saveall": True,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, res.diagnostics.errors()
    fn = ctx._cpp_units[0].extern_c_blocks[0].functions[0]
    cpp = ctx._emitted[str(src)]["cpp"]
    return ctx.bound_program, [*fn.early_decls, *fn.body], cpp


class TestEquivUnindexedArraysSave:
    def test_shared_buffer_allocated_under_save(self, tmp_path: Path) -> None:
        """SAVE'd (--fno-automatic) unindexed char/int array pair gets a static shared buffer."""
        bp, decls, _cpp = _compile_ofp(tmp_path)
        eq_plan = next(sp for sp in bp.storage if sp.storage_id.kind is StorageKind.EQUIVALENCE)
        assert eq_plan.lifetime is StorageLifetime.SAVED
        bufs = [
            d for d in decls
            if isinstance(d, CppVarDecl) and d.name.startswith("_f2c_equiv_")
        ]
        assert bufs, (
            "SAVE'd unindexed char/int array EQUIVALENCE must allocate a "
            "shared _f2c_equiv_* buffer"
        )
        assert bufs[0].is_static

    def test_wider_view_not_bound_to_narrow_storage(self, tmp_path: Path) -> None:
        """FMT must bind into the shared buffer, never into CFMT's 300B storage."""
        _bp, decls, _cpp = _compile_ofp(tmp_path)
        decl_fmt = next(d for d in decls if isinstance(d, CppVarDecl) and d.name == "fmt")
        refs = equiv_ref_names(decl_fmt.init_expr)
        rendered = decl_fmt.init_expr.render() if decl_fmt.init_expr is not None else (decl_fmt.ref_init or "")
        assert "cfmt" not in refs and "&cfmt" not in rendered and "cfmt." not in rendered, rendered
        assert "_f2c_equiv_" in rendered, f"wider integer member must bind into shared buffer, got: {rendered}"

    def test_buffer_covers_widest_member(self, tmp_path: Path) -> None:
        """The buffer must span the widest member: 300 ints * 4 B = 1200 B."""
        bp, _decls, cpp = _compile_ofp(tmp_path)
        eq_plan = next(sp for sp in bp.storage if sp.storage_id.kind is StorageKind.EQUIVALENCE)
        sz = eq_plan.byte_size.cases[0].value
        assert isinstance(sz, StaticByteExtent) and sz.byte_count >= 1200
        assert "char _f2c_equiv_" in cpp and "[1200]" in cpp
