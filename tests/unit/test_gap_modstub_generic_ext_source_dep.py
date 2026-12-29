"""Prebuilt gfortran .mod stubs must preserve generic extensions from non-.mod deps.

Provenance:
  - Issue #26 (P2-1): ``src/alforce/abi/gfortran_mod.py`` had an asymmetry
    between extending an imported generic (``gsrc is not None``) and defining a
    local generic (``gsrc is None``): when a specific member comes from another
    resolvable module whose ``.mod`` file is unavailable (``mdep is None``,
    e.g., resolved via Fortran source / ``.f2cmod`` / manifest rather than a
    prebuilt ``.mod``), the local-generic path imported the member
    (``if mdep is None or ...``), whereas the extended-generic path guarded on
    ``if mdep is not None:`` and silently dropped the extension member.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from alforce.abi.gfortran_mod import gfortran_mod_to_fortran_stub
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

BASE_MOD_SRC = """\
module gext_base
  implicit none
  public :: combine_val
  interface combine_val
    module procedure combine_i4
  end interface combine_val
contains
  subroutine combine_i4(x)
    integer, intent(inout) :: x
    x = x + 1
  end subroutine combine_i4
end module gext_base
"""

SRC_DEP_MOD_SRC = """\
module gext_src_dep
  implicit none
  public :: combine_r4
contains
  subroutine combine_r4(x)
    real, intent(inout) :: x
    x = x + 1.0
  end subroutine combine_r4
end module gext_src_dep
"""

MID_MOD_SRC = """\
module gext_mid
  use gext_base, only: combine_val
  use gext_src_dep, only: combine_r4
  implicit none
  private
  public :: combine_val
  interface combine_val
    module procedure combine_r4
  end interface combine_val
end module gext_mid
"""

CONSUMER_SRC = """\
module gext_consumer
  use gext_mid, only: combine_val
  implicit none
contains
  subroutine run_both(i, r)
    integer, intent(inout) :: i
    real, intent(inout) :: r
    call combine_val(i)
    call combine_val(r)
  end subroutine run_both
end module gext_consumer
"""


def test_prebuilt_mod_stub_generic_extension_from_source_only_dep(tmp_path: Path) -> None:
    """Extending an imported generic with a member from a source-only module (mdep is None)."""
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required to generate prebuilt .mod fixtures")

    inc_dir = tmp_path / "inc"
    inc_dir.mkdir(parents=True, exist_ok=True)

    base_path = tmp_path / "gext_base.f90"
    src_dep_path = tmp_path / "gext_src_dep.f90"
    mid_path = tmp_path / "gext_mid.f90"
    base_path.write_text(BASE_MOD_SRC, encoding="utf-8")
    src_dep_path.write_text(SRC_DEP_MOD_SRC, encoding="utf-8")
    mid_path.write_text(MID_MOD_SRC, encoding="utf-8")

    for src in (base_path, src_dep_path, mid_path):
        subprocess.run(
            [gfortran, "-fsyntax-only", f"-I{inc_dir}", f"-J{inc_dir}", str(src)],
            check=True,
        )

    # Keep gext_base.mod and gext_mid.mod as prebuilt .mod files, but delete
    # gext_src_dep.mod and provide gext_src_dep.f90 as Fortran source instead.
    # During stub decoding of gext_mid.mod, can_resolve_module("gext_src_dep")
    # is True while _get_dep_info("gext_src_dep") is None.
    base_path.unlink()
    mid_path.unlink()
    (inc_dir / "gext_src_dep.mod").unlink()

    stub = gfortran_mod_to_fortran_stub(
        inc_dir / "gext_mid.mod",
        "gext_mid",
        can_resolve_module=lambda m: m in {"gext_base", "gext_src_dep"},
    )
    assert stub is not None
    assert "use gext_src_dep, only: combine_r4" in stub, stub
    assert "module procedure combine_r4" in stub, stub

    consumer_path = tmp_path / "gext_consumer.f90"
    consumer_path.write_text(CONSUMER_SRC, encoding="utf-8")

    parsed_dep = parse_source_file(src_dep_path, include_dirs=[str(inc_dir)])
    parsed_consumer = parse_source_file(consumer_path, include_dirs=[str(inc_dir)])
    assert parsed_dep["status"] == "ok", parsed_dep.get("errors")
    assert parsed_consumer["status"] == "ok", parsed_consumer.get("errors")

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    ctx.mod_dirs = (str(inc_dir),)

    res = create_full_pipeline().run(
        ctx,
        {"step": "parse", "files": [parsed_dep, parsed_consumer]},
        fail_fast=False,
    )
    errs = [str(diag) for diag in res.diagnostics.errors()]
    assert not errs, errs
    emitted_cpp = ctx._emitted[str(consumer_path)]["cpp"]
    assert "F2C_ABI_MODULE(gext_base, combine_i4)" in emitted_cpp, emitted_cpp
    assert "F2C_ABI_MODULE(gext_src_dep, combine_r4)" in emitted_cpp, emitted_cpp
    assert "F2C_ABI_PROC(combine_val)" not in emitted_cpp, emitted_cpp
