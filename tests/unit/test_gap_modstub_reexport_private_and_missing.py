"""Prebuilt gfortran .mod stubs must not emit invalid USE, ONLY imports.

Provenance:
  - ``build_openfast`` ``[transpile-bisect]`` isolated ``glue-codes/labview/src/WaveTank.f90``,
    which ``USE``s prebuilt ``.mod`` files (``nwtc_library.mod``, ``nwtc_io.mod``,
    ``wavetank_types.mod``, etc.) produced by gfortran.
  - Three bugs in ``gfortran_mod_to_fortran_stub`` (``src/alforce/abi/gfortran_mod.py``)
    cause thousands of ``error[E_CONFLICT]: '<sym>' is PRIVATE or missing in MODULE '<mod>'``
    failures during ``association-closure``:
      1. Transitive re-export of a PUBLIC generic interface whose specific module
         procedures are PRIVATE in the defining module (e.g. ``ModReg`` ->
         ``NWTC_Library_Types`` -> ``NWTC_Library`` for ``RegPack``): gfortran records
         the intermediate module as the generic's ``gmod`` while keeping the defining
         module on each member symbol, causing ``gfortran_mod_to_fortran_stub`` to emit
         ``use <def_mod>, only: <private_member>``.
      2. Re-export of ``PARAMETER`` constants skipped by the defining module's stub
         (e.g. ``LOGICAL, PARAMETER :: KBInputOK = .TRUE.`` where gfortran's s-expr
         stores ``1`` as an ``int`` so ``_as_str(node[3])`` returns ``""``, as well as
         ``REAL`` and derived-type ``PARAMETER`` constants): the defining stub omits the
         declaration, while downstream ``.mod`` stubs still emit
         ``use <def_mod>, only: <param>``.
      3. Transitive re-export of intrinsic-module generics not registered in ALForce's
         intrinsic tables (e.g. ``ieee_class`` / ``ieee_is_negative`` via
         ``ieee_arithmetic`` -> ``NWTC_Num`` -> ``NWTC_Library``): the first user module
         stub omits the unregistered intrinsic generic, while the second user module sees
         a non-intrinsic ``gmod`` and emits ``use <first_mod>, only: ieee_class``.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

PRIV_GEN_BASE_SRC = """\
module pg_base
  implicit none
  private
  public :: pack_val
  interface pack_val
    module procedure pack_i4
  end interface pack_val
contains
  subroutine pack_i4(val)
    integer, intent(inout) :: val
    val = val + 1
  end subroutine pack_i4
end module pg_base
"""

PRIV_GEN_MID_SRC = """\
module pg_mid
  use pg_base
  implicit none
end module pg_mid
"""

PRIV_GEN_TOP_SRC = """\
module pg_top
  use pg_mid
  use pg_base
  implicit none
end module pg_top
"""

PRIV_GEN_CONSUMER_SRC = """\
module pg_consumer
  use pg_top
  implicit none
contains
  subroutine run_pack(val)
    integer, intent(inout) :: val
    call pack_val(val)
  end subroutine run_pack
end module pg_consumer
"""

PARAM_BASE_SRC = """\
module pm_base
  implicit none
  type, public :: ver_t
    integer :: major
  end type ver_t
  logical, parameter :: flag_ok = .true.
  real, parameter :: scale_val = 2.5
  type(ver_t), parameter :: ver_info = ver_t(1)
end module pm_base
"""

PARAM_FACADE_SRC = """\
module pm_facade
  use pm_base
  implicit none
end module pm_facade
"""

PARAM_CONSUMER_SRC = """\
module pm_consumer
  use pm_facade
  implicit none
contains
  subroutine check_flag(res)
    integer, intent(out) :: res
    if (flag_ok) then
      res = 1
    else
      res = 0
    end if
  end subroutine check_flag
end module pm_consumer
"""

IEEE_MID_SRC = """\
module ie_mid
  use, intrinsic :: ieee_arithmetic
  implicit none
contains
  subroutine noop_mid(val)
    integer, intent(inout) :: val
    val = val + 1
  end subroutine noop_mid
end module ie_mid
"""

IEEE_TOP_SRC = """\
module ie_top
  use ie_mid
  implicit none
end module ie_top
"""

IEEE_CONSUMER_SRC = """\
module ie_consumer
  use ie_top
  implicit none
contains
  subroutine call_mid(val)
    integer, intent(inout) :: val
    call noop_mid(val)
  end subroutine call_mid
end module ie_consumer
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


def _run_consumer_pipeline(
    tmp_path: Path,
    inc_dir: Path,
    consumer_name: str,
    consumer_src: str,
) -> list[str]:
    consumer = tmp_path / consumer_name
    consumer.write_text(consumer_src, encoding="utf-8")
    subprocess.run(
        [
            shutil.which("gfortran") or "gfortran",
            "-fsyntax-only",
            f"-I{inc_dir}",
            f"-J{inc_dir}",
            str(consumer),
        ],
        check=True,
    )
    parsed = parse_source_file(consumer, include_dirs=[str(inc_dir)])
    assert parsed["status"] == "ok", parsed.get("errors")
    res = create_full_pipeline().run(
        _make_ctx(inc_dir),
        {"step": "parse", "files": [parsed]},
        fail_fast=False,
    )
    return [str(diag) for diag in res.diagnostics.errors()]


def test_prebuilt_mod_stub_transitive_generic_with_private_member(tmp_path: Path) -> None:
    """Three-level re-export of a PUBLIC generic must not USE, ONLY its PRIVATE member."""
    inc_dir = _build_prebuilt_mods(
        tmp_path,
        [
            ("pg_base.f90", PRIV_GEN_BASE_SRC),
            ("pg_mid.f90", PRIV_GEN_MID_SRC),
            ("pg_top.f90", PRIV_GEN_TOP_SRC),
        ],
    )
    errs = _run_consumer_pipeline(tmp_path, inc_dir, "pg_consumer.f90", PRIV_GEN_CONSUMER_SRC)
    assert not errs, errs


def test_prebuilt_mod_stub_reexport_logical_and_nonint_parameters(tmp_path: Path) -> None:
    """Re-exporting LOGICAL/REAL/derived PARAMETERs must not dangle in USE, ONLY."""
    inc_dir = _build_prebuilt_mods(
        tmp_path,
        [
            ("pm_base.f90", PARAM_BASE_SRC),
            ("pm_facade.f90", PARAM_FACADE_SRC),
        ],
    )
    errs = _run_consumer_pipeline(tmp_path, inc_dir, "pm_consumer.f90", PARAM_CONSUMER_SRC)
    assert not errs, errs


def test_prebuilt_mod_stub_transitive_reexport_unregistered_intrinsic_generic(
    tmp_path: Path,
) -> None:
    """Transitive re-export of unregistered intrinsic generics must not fail USE, ONLY."""
    inc_dir = _build_prebuilt_mods(
        tmp_path,
        [
            ("ie_mid.f90", IEEE_MID_SRC),
            ("ie_top.f90", IEEE_TOP_SRC),
        ],
    )
    errs = _run_consumer_pipeline(tmp_path, inc_dir, "ie_consumer.f90", IEEE_CONSUMER_SRC)
    assert not errs, errs
