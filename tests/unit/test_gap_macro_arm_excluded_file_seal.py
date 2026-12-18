"""Batch isolation crash while sealing a file with a macro-expanded PARAMETER.

Provenance:
  - ``build_tblite/pipeline.log`` (2026-12-18): the 477-file tblite transpile
    batch aborted in ``semantic-seal`` with
    ``AttributeError: 'MacroExpansionArmID' object has no attribute
    'conditional_origin'`` at ``src/alforce/hir/bound_program.py``
    ``_filter_excluded_files`` (``arm_directives`` filter).
  - ``benchmark/028-tblite/tblite/src/tblite/features.F90``: module
    parameters initialized from a ``#ifndef TBLITE_HAS_DDX`` /
    ``#define`` / ``#endif`` macro choice (``integer, parameter :: ... =
    TBLITE_HAS_DDX /= 0``), which registers ``MacroExpansionArmID`` entries in
    the builder's ``arm_directives``.
  - A sibling file in the batch is refused (an unresolved ``USE``), so
    ``validate_and_seal`` takes the ``excluded_files`` path and runs
    ``_filter_excluded_files`` over every collection, including
    ``arm_directives``.

``MacroExpansionArmID`` carries ``invocation_origin``, not
``conditional_origin``; the filter reads the latter unconditionally, so any
batch that combines one macro-parameter file with one refused sibling crashes
the whole pipeline instead of dropping only the refused file's records.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

GOOD_SRC = """\
#ifndef GAP_HAS_FEATURE
#define GAP_HAS_FEATURE 0
#endif
module feature_mod
  implicit none
  logical, parameter :: use_feature = GAP_HAS_FEATURE /= 0
end module feature_mod
"""

BAD_SRC = """\
module bad_mod
  use missing_dep_mod, only : payload
  implicit none
end module bad_mod
"""


def _run(tmp_path: Path, files: list[tuple[str, str]]):
    tmp_path.mkdir(parents=True, exist_ok=True)
    parsed = []
    for name, source in files:
        path = tmp_path / name
        path.write_text(source, encoding="utf-8")
        result = parse_source_file(path, include_dirs=[str(tmp_path)])
        assert result["status"] == "ok", result.get("errors")
        parsed.append(result)
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(
        ctx, {"step": "parse", "files": parsed}, fail_fast=False,
    )
    return ctx, res


def test_macro_parameter_alone_emits(tmp_path: Path) -> None:
    """Control: the macro-parameter module converts cleanly on its own."""
    ctx, res = _run(tmp_path / "alone", [("good.f90", GOOD_SRC)])
    assert res.ok, res.diagnostics.errors()
    assert sorted(Path(p).name for p in ctx._emitted) == ["good.f90"]


def test_refused_sibling_seals_macro_arm_directives(tmp_path: Path) -> None:
    """A refused sibling must drop only its own records, not crash the seal."""
    ctx, res = _run(
        tmp_path / "batch",
        [("good.f90", GOOD_SRC), ("bad.f90", BAD_SRC)],
    )
    emitted_names = sorted(Path(p).name for p in ctx._emitted)
    assert emitted_names == ["good.f90"], (
        "refused sibling suppressed the macro-parameter file: "
        f"emitted={emitted_names}, errors={[str(d) for d in res.diagnostics.errors()][:4]}"
    )
    assert "GAP_HAS_FEATURE" in ctx._emitted[
        next(p for p in ctx._emitted if p.endswith("good.f90"))
    ]["cpp"]
