"""Tests for stamping top-level guarded unit scopes with node.origin.file_id.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/util.F + tests.inc
    (an include-guard macro in ``tests.inc`` causes a top-level
    ``SourceChoice`` wrapping program units of ``util.F`` to carry the
    header's ``origin.file_id`` and therefore sit in the header's
    ``SourceFile.root_items`` rather than ``util.F``'s).

When ``ScopeCollectPass`` iterates ``sf.root_items``, top-level program units
inside that root item must receive a ``ScopeID`` stamped with
``node.origin.file_id`` (their defining source file), not ``sf.file_id``
(the included file whose ``SourceChoice`` enclosed them), so downstream
invalid-subdomain matching finds same-file ``SOURCE_INVALID`` records.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def test_top_level_guarded_unit_uses_defining_file_id_not_include_choice_file_id(
    tmp_path: Path,
) -> None:
    (tmp_path / "inc_guard.inc").write_text(
        "#ifndef MY_INC_GUARD\n"
        "#define MY_INC_GUARD\n"
        "#define NDIMS 4\n"
        "#define MAX_RANK 3\n"
        "#endif\n"
        "      CHARACTER*(2+MAX_RANK) VAR_NAME(NDIMS)\n"
        "      COMMON /MYCOM/ VAR_NAME\n"
        "      INTEGER EXT_FN\n",
        encoding="utf-8",
    )
    src = tmp_path / "tu.F"
    src.write_text(
        "      SUBROUTINE DEF_VARS(I)\n"
        "      IMPLICIT NONE\n"
        "      INTEGER I, ERR\n"
        '#include "inc_guard.inc"\n'
        "      ERR = EXT_FN(VAR_NAME(I))\n"
        "      END\n"
        "#ifdef USE_EXTREME\n"
        "      SUBROUTINE OPT_SUB()\n"
        "      IMPLICIT NONE\n"
        '#include "inc_guard.inc"\n'
        "      END\n"
        "#else\n"
        "      SUBROUTINE OPT_SUB()\n"
        "      IMPLICIT NONE\n"
        '#include "inc_guard.inc"\n'
        "      END\n"
        "#endif\n",
        encoding="utf-8",
    )
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, list(res.diagnostics.errors())
    assert ctx.bound_program is not None
    assert all(
        rec.scope_id.file_id == rec.scope_id.owner_node.origin.file_id
        for rec in ctx.bound_program.invalid_subdomains
    )
    assert getattr(ctx, "_cpp_units", None), "expected lowered C++ translation units"
