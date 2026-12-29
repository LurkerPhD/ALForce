"""Prebuilt gfortran .mod stubs must preserve entity identity for re-exported symbols.

Provenance:
  - ``build_openfast`` ``[transpile-bisect]`` isolated ``glue-codes/labview/src/WaveTank_IO.f90``,
    which ``USE``s ``ISO_C_BINDING``, ``NWTC_Library``, ``NWTC_IO``, and ``WaveTank_Types``.
  - When ``NWTC_Library`` and ``NWTC_IO`` are loaded from prebuilt ``.mod`` files via
    ``gfortran_mod_to_fortran_stub`` (``src/alforce/abi/gfortran_mod.py``), every public
    re-exported entity (including intrinsic ``__iso_c_binding`` symbols such as ``c_float``,
    ``c_double``, ``c_int``, ``c_ptr``, ``c_associated``, as well as user entities re-exported
    across multiple ``.mod`` files such as ``intki``, ``tab``, and derived types) is emitted
    as a fresh local declaration in each stub module rather than re-exported via ``USE`` from
    its defining module (recorded in ``sym.module``).
  - As a result, any consumer that ``USE``s ``ISO_C_BINDING`` alongside a prebuilt ``.mod``
    that also ``USE``s ``ISO_C_BINDING``, or that ``USE``s two prebuilt ``.mod`` files sharing
    a common transitive dependency (diamond ``USE``), fails semantic analysis with:
      ``error[E_USE_AMBIGUOUS]: ambiguous USE reference to 'c_float'``
      ``error[E_USE_AMBIGUOUS]: ambiguous USE reference to 'my_kind'``
      ``error[E_UNBOUND]: derived type 'TYPE(BOX_T)' could not be resolved``
      ``error[E_UNBOUND]: dummy or result 'c_ptr_1' has no type covering its unit``
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

C_FACADE_MOD_SRC = """\
module c_reexp_facade
  use iso_c_binding
  implicit none
  type, public :: c_box_t
    real(c_float) :: val = 0.0_c_float
    type(c_ptr) :: ptr = c_null_ptr
  end type c_box_t
end module c_reexp_facade
"""

C_CONSUMER_SRC = """\
module c_reexp_consumer
  use iso_c_binding
  use c_reexp_facade
  implicit none
contains
  subroutine set_val(box, x)
    type(c_box_t), intent(inout) :: box
    real(c_float), intent(in) :: x
    integer(c_int) :: n
    n = 1_c_int
    box%val = x + real(n, c_float)
  end subroutine set_val
end module c_reexp_consumer
"""

DIAMOND_BASE_SRC = """\
module dia_base
  implicit none
  integer, parameter :: my_kind = 4
  type, public :: box_t
    integer(my_kind) :: val = 0_my_kind
  end type box_t
contains
  subroutine bump_box(box)
    type(box_t), intent(inout) :: box
    box%val = box%val + 1_my_kind
  end subroutine bump_box
end module dia_base
"""

DIAMOND_FACADE_SRC = """\
module dia_facade
  use dia_base
  implicit none
end module dia_facade
"""

DIAMOND_CONSUMER_SRC = """\
module dia_consumer
  use dia_base
  use dia_facade
  implicit none
contains
  subroutine run_bump(box)
    type(box_t), intent(inout) :: box
    integer(my_kind) :: k
    k = 1_my_kind
    call bump_box(box)
    box%val = box%val + k
  end subroutine run_bump
end module dia_consumer
"""


def _make_ctx(inc_dir: Path) -> PassContext:
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    ctx.mod_dirs = (str(inc_dir),)
    return ctx


def _build_prebuilt_mods(tmp_path: Path, sources: list[tuple[str, str]]) -> Path:
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required to generate prebuilt .mod fixtures")
    inc_dir = tmp_path / "inc"
    inc_dir.mkdir(parents=True, exist_ok=True)
    for filename, src in sources:
        src_path = tmp_path / filename
        src_path.write_text(src, encoding="utf-8")
        subprocess.run(
            [gfortran, "-fsyntax-only", f"-I{inc_dir}", f"-J{inc_dir}", str(src_path)],
            check=True,
        )
        src_path.unlink()
    return inc_dir


def test_prebuilt_mod_stub_reexport_iso_c_binding_no_ambiguity(tmp_path: Path) -> None:
    """USE iso_c_binding alongside a prebuilt .mod that re-exports it must not be ambiguous."""
    inc_dir = _build_prebuilt_mods(tmp_path, [("c_reexp_facade.f90", C_FACADE_MOD_SRC)])
    assert (inc_dir / "c_reexp_facade.mod").is_file()

    consumer = tmp_path / "c_reexp_consumer.f90"
    consumer.write_text(C_CONSUMER_SRC, encoding="utf-8")
    subprocess.run(
        [shutil.which("gfortran") or "gfortran", "-fsyntax-only", f"-I{inc_dir}", f"-J{inc_dir}", str(consumer)],
        check=True,
    )

    parsed = parse_source_file(consumer, include_dirs=[str(inc_dir)])
    assert parsed["status"] == "ok", parsed.get("errors")

    res = create_full_pipeline().run(
        _make_ctx(inc_dir), {"step": "parse", "files": [parsed]}, fail_fast=False,
    )
    errs = list(res.diagnostics.errors())
    assert not errs, [str(d) for d in errs]


def test_prebuilt_mod_stub_diamond_reexport_no_ambiguity(tmp_path: Path) -> None:
    """Diamond USE of two prebuilt .mod files sharing an entity must preserve identity."""
    inc_dir = _build_prebuilt_mods(
        tmp_path,
        [("dia_base.f90", DIAMOND_BASE_SRC), ("dia_facade.f90", DIAMOND_FACADE_SRC)],
    )
    assert (inc_dir / "dia_base.mod").is_file()
    assert (inc_dir / "dia_facade.mod").is_file()

    consumer = tmp_path / "dia_consumer.f90"
    consumer.write_text(DIAMOND_CONSUMER_SRC, encoding="utf-8")
    subprocess.run(
        [shutil.which("gfortran") or "gfortran", "-fsyntax-only", f"-I{inc_dir}", f"-J{inc_dir}", str(consumer)],
        check=True,
    )

    parsed = parse_source_file(consumer, include_dirs=[str(inc_dir)])
    assert parsed["status"] == "ok", parsed.get("errors")

    res = create_full_pipeline().run(
        _make_ctx(inc_dir), {"step": "parse", "files": [parsed]}, fail_fast=False,
    )
    errs = list(res.diagnostics.errors())
    assert not errs, [str(d) for d in errs]
