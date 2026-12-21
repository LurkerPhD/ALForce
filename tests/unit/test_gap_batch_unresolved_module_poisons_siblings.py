"""Batch isolation: one file's unresolved USE must not poison sibling files.

Provenance:
  - ``build_tblite/pipeline.log`` (2026-12-18): the 477-file tblite conversion
    produced 0 ``.cpp`` files with 50991 diagnostics.  ``app/argument.f90``
    converts cleanly on its own, but in the full batch it failed together with
    every other file.
  - ``benchmark/028-tblite/tblite/build/_deps/toml-f-src/test/unit/*.f90``
    ``use testdrive`` — ``testdrive`` is not in the conversion set, so those
    few files carry an unsupported construct
    (``[R3] unresolved module 'testdrive'``).
  - The cascade then emitted corpus-wide garbage such as
    ``E_CONFLICT: too many actual arguments for 'gen_oh6'`` and
    ``E_STORAGE_LAYOUT: derived type 'argument' component 'raw' has no bound
    declaration`` — errors about code that converts cleanly in isolation.

The batch pipeline is documented to isolate a per-file failure
(``step6_transpile`` runs ``fail_fast=False``: "a per-file
lowering/validation failure must not abort the whole batch — EmitPass still
runs and emits every file that converted successfully").  Here a single
sibling module with an unresolved USE module makes ``semantic-solve`` bail
before solving any declarations, so the innocent module in the same batch
also produces no C++ (and gets bogus argument-count / storage-layout errors).
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

GOOD_SRC = """\
module good_mod
  implicit none
  type :: box
    integer :: n = 0
  end type box
contains
  subroutine set_box(b, n)
    type(box), intent(inout) :: b
    integer, intent(in) :: n
    b%n = n
  end subroutine set_box
  subroutine bump(b)
    type(box), intent(inout) :: b
    call set_box(b, 42)
  end subroutine bump
end module good_mod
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


def test_good_file_emits_alone(tmp_path: Path) -> None:
    """Control: the good module converts cleanly when it is the only input."""
    ctx, res = _run(tmp_path / "alone", [("good.f90", GOOD_SRC)])
    assert res.ok, res.diagnostics.errors()
    assert len(ctx._cpp_units) == 1
    assert [Path(p).name for p in ctx._emitted] == ["good.f90"]


def test_sibling_unresolved_module_does_not_poison_good_file(tmp_path: Path) -> None:
    """A sibling file with an unresolved USE must not suppress the good file's C++."""
    ctx, res = _run(
        tmp_path / "batch",
        [("good.f90", GOOD_SRC), ("bad.f90", BAD_SRC)],
    )
    emitted_names = sorted(Path(p).name for p in ctx._emitted)
    assert emitted_names == ["good.f90"], (
        "unresolved module in bad.f90 suppressed good.f90 output: "
        f"emitted={emitted_names}, units={len(ctx._cpp_units)}"
    )
    good_errors = [
        d for d in res.diagnostics.errors()
        if d.message and any(
            word in d.message for word in ("set_box", "'box'")
        )
    ]
    assert not good_errors, [str(d) for d in good_errors[:4]]
