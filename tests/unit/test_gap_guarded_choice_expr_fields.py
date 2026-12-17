"""Regression tests for lowering SourceChoice statement expression fields.

When a macro expands to a guarded ``SourceChoice`` occupying an expression
field directly (``Assignment.value``, ``DoLoop.end``, ``IfStmt.condition``,
``SelectCase.expression``), ``bound_stmt`` and ``_stmt_constructs`` must
lower all live alternatives under their guards instead of asserting
``isinstance(field, SourceChild)``.
"""

from __future__ import annotations

from pathlib import Path

from alforce.hir.semantic_builder import source_single_field
from alforce.hir.source_model import SourceChoice
from alforce.hir.source_program_builder import source_program_from_data
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def test_guarded_choice_expression_fields_lower_cleanly(tmp_path: Path):
    source = """\
#ifdef USE_ALT
#define MY_VAL 20
#define MY_COND .true.
#else
#define MY_VAL 10
#define MY_COND .false.
#endif
      program main
      implicit none
      integer n, i, s, r
      n = MY_VAL
      s = 0
      do i = 1, MY_VAL
        s = s + i
      end do
      r = 0
      if (MY_COND) then
        r = 100
      else
        r = 1
      end if
      select case (MY_VAL)
      case (10)
        r = r + 10
      case default
        r = r + 20
      end select
      write(*, *) n, s, r
      end
"""
    src = tmp_path / "choice_expr_fields.F"
    src.write_text(source, encoding="utf-8")
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")

    prog = source_program_from_data(parsed["source_program"])
    choice_fields = {
        (str(node.node_id.structural_path[1]), fn)
        for node in prog.nodes
        if len(node.node_id.structural_path) > 1
        and node.node_id.structural_path[1] in ("Assignment", "DoLoop", "IfBlock", "SelectCase")
        for fn in ("value", "end", "condition", "expression")
        if (fn,) in {f.field_key for f in node.fields}
        and isinstance(source_single_field(node, fn), SourceChoice)
    }
    assert ("Assignment", "value") in choice_fields
    assert ("DoLoop", "end") in choice_fields
    assert ("IfBlock", "condition") in choice_fields
    assert ("SelectCase", "expression") in choice_fields

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, res.diagnostics.errors()
    assert getattr(ctx, "_cpp_units", None), "expected lowered C++ translation unit"
