"""A kind/length selector inside a declaration is not a variable reference.

Verifies on Path A (SourceProgram -> BoundProgram -> CppIR) that:
1. Declaration SourceNodes expose length_expr / length_selector and kind_expr /
   kind_selector in the Path A schema;
2. A length/kind expression such as ``CHARACTER(1*4) :: WHICH`` or
   ``CHARACTER(1*BYTE) :: WHICH`` (with PARAMETER BYTE) is consumed by the
   declaration's type without minting an implicit variable or emitting W001.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.hir.source_model import (  # noqa: E402
    SOURCE_AST_FIELD_REGISTRY,
    SOURCE_PROGRAM_NODE_FIELD_REGISTRY,
    SourceSyntaxClass,
    validate_source_node_schema,
)
from alforce.passes.infrastructure import PassContext  # noqa: E402
from alforce.passes.pipeline_def import create_full_pipeline  # noqa: E402
from alforce.steps.step2_preproc import _build_preproc_file_record  # noqa: E402
from alforce.steps.step3_parse import _parse_file_worker, parse_file_to_source_program  # noqa: E402


CHAR_LEN_KIND = """\
      SUBROUTINE GAP_CHAR_KIND(A)
      CHARACTER(1*4) :: WHICH
      INTEGER :: A
      WHICH = 'X'
      WRITE(*,*) A, WHICH
      END
"""

CHAR_LEN_PARAM = """\
      SUBROUTINE GAP_CHAR_PARAM(A)
      INTEGER, PARAMETER :: BYTE = 1
      CHARACTER(1*BYTE) :: WHICH
      INTEGER :: A
      WHICH = 'X'
      WRITE(*,*) A, WHICH
      END
"""


def _run_pipeline(src: str, tmp_path: Path, name: str = "u.f"):
    f = tmp_path / name
    f.write_text(src, encoding="utf-8")
    preproc = _build_preproc_file_record(
        {"id": f.stem, "path": str(f), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(preproc)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config(
        {
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        }
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    return res, ctx


def test_a_declaration_does_expose_length_and_kind_selectors(tmp_path: Path) -> None:
    """Path A Declaration SourceNodes expose length_expr/kind_expr and length_selector."""
    decl_fields = SOURCE_PROGRAM_NODE_FIELD_REGISTRY[SourceSyntaxClass.DECLARATION]
    assert "length_expr" in decl_fields
    assert "kind_expr" in decl_fields
    assert "length_expr" in SOURCE_AST_FIELD_REGISTRY[SourceSyntaxClass.DECLARATION]

    f = tmp_path / "decl.f"
    f.write_text(CHAR_LEN_KIND, encoding="utf-8")
    prog = parse_file_to_source_program(str(f), [str(tmp_path)], "gfortran")
    decls = [n for n in prog.nodes if n.syntax_class is SourceSyntaxClass.DECLARATION]
    assert decls
    for d in decls:
        validate_source_node_schema(d)
    char_decls = [
        d for d in decls
        if any(
            fld.field_key == ("var_type",)
            and any(getattr(it, "value", None) == "CHARACTER" for it in fld.items)
            for fld in d.fields
        )
    ]
    assert len(char_decls) == 1
    field_keys = {fld.field_key[0] for fld in char_decls[0].fields if fld.field_key}
    assert "length_expr" in field_keys
    assert "length_selector" in field_keys


def test_a_length_kind_expression_is_not_an_implicit_variable(tmp_path: Path) -> None:
    """``CHARACTER(1*4)`` must not mint a variable or emit W001."""
    res, ctx = _run_pipeline(CHAR_LEN_KIND, tmp_path, "u.f")
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    bad = [
        d for d in res.diagnostics.warnings()
        if d.code == "W001" and "implicitly typed" in d.message.lower()
    ]
    assert not bad, (
        "a declaration's length/kind expression minted an implicit variable "
        f"and warned about it: {[d.message for d in bad]}"
    )
    bp = ctx.bound_program
    assert bp is not None
    var_names = {
        np.emitted_name
        for ent in bp.entities
        for np in bp.names_for(ent.entity_id)
    }
    assert {"a", "which"} <= var_names
    assert len(bp.entities) <= 3  # subroutine + a + which only


def test_parameter_in_length_selector_does_not_mint_implicit_variable(tmp_path: Path) -> None:
    """``CHARACTER(1*BYTE)`` uses PARAMETER BYTE without spurious implicit warnings."""
    res, ctx = _run_pipeline(CHAR_LEN_PARAM, tmp_path, "p.f")
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    bad = [
        d for d in res.diagnostics.warnings()
        if d.code == "W001" and "byte" in d.message.lower()
    ]
    assert not bad, f"spurious implicit warning on length selector PARAMETER: {bad}"
    cpp = "\n".join(v.get("cpp", "") for v in ctx._emitted.values())
    assert "f2c::fstring<1>" in cpp
