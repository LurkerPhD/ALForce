"""Regression: unbound reference in a contained procedure whose enclosing module
has a missing ``USE`` provider must not be misclassified as ``[source_invalid]``.

Minimal repro extracted from ``build_tblite`` (``toml-f-src/test/unit/build.f90``):
``tftest_build`` has ``use tomlf`` and ``implicit none`` at module scope; its
contained subroutine ``table_real_dp`` only has ``use`` statements for other
modules and references ``toml_stat%type_mismatch`` imported by the parent module.

In ``CollectionValidationPass`` (``src/alforce/passes/collection_validation.py``),
``has_missing_use`` only inspects ``builder.use_records(ref.scope_id)`` instead
of walking enclosing scopes, so when ``tomlf`` is unavailable the reference is
reported as ``[source_invalid] unbound reference 'toml_stat': guard not covered
by visible declaration`` instead of ``[input_missing] ... (missing USE provider)``.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


def _run_source(tmp_path: Path, filename: str, source: str):
    path = tmp_path / filename
    path.write_text(source, encoding="utf-8")
    parsed = parse_file_entry(
        {"id": path.stem, "path": str(path), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(
        ctx,
        {"step": "parse", "files": [parsed]},
        fail_fast=False,
    )
    return ctx, res


def test_parent_module_missing_use_not_reported_as_source_invalid(
    tmp_path: Path,
) -> None:
    """Missing USE on the enclosing module classifies unbound refs as input_missing."""
    src = """\
module m_test
   use missing_mod_tomlf
   implicit none
contains
   subroutine sub()
      use other_mod_present, only : dummy_t
      type(dummy_t) :: d
      integer :: stat
      stat = toml_stat%type_mismatch + d%x
   end subroutine sub
end module m_test

module other_mod_present
   implicit none
   type :: dummy_t
      integer :: x
   end type dummy_t
end module other_mod_present
"""
    _ctx, res = _run_source(tmp_path, "parent_missing_use.f90", src)
    unbound_msgs = [
        d.message
        for d in res.diagnostics.errors()
        if d.code == "E_UNBOUND" and "'toml_stat'" in d.message
    ]
    assert unbound_msgs, "expected an E_UNBOUND diagnostic for 'toml_stat'"
    assert not any("[source_invalid]" in msg for msg in unbound_msgs), (
        f"parent module missing USE misclassified as source_invalid: {unbound_msgs}"
    )
    assert any("[input_missing]" in msg for msg in unbound_msgs), (
        f"expected [input_missing] classification for missing USE provider: {unbound_msgs}"
    )
