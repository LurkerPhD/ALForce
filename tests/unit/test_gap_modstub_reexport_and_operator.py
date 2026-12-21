"""Prebuilt gfortran .mod stubs must preserve re-exported entities and operator interfaces.

Provenance:
  - ``build_tblite`` ``[transpile-bisect]`` on ``build/_deps/toml-f-src/test/unit/build.f90``:
    when the failing subset does not include the ``tomlf`` sources, ``alforce`` synthesizes
    module stubs from prebuilt ``.mod`` files via ``gfortran_mod_to_fortran_stub``
    (``src/alforce/abi/gfortran_mod.py``).
  - The generated stubs fail ``association-closure`` with:
      ``error[E_CONFLICT]: 'new_table' is PRIVATE or missing in MODULE 'tomlf_type'``
      ``error[E_CONFLICT]: 'toml_table' is PRIVATE or missing in MODULE 'tomlf_type'``
      ``error[E_CONFLICT]: 'toml_key' is PRIVATE or missing in MODULE 'tomlf_type'``
      ``error[E_CONFLICT]: 'operator(==)' is PRIVATE or missing in MODULE 'tomlf_datetime'``
  - Root causes in ``src/alforce/abi/gfortran_mod.py``:
      1. Lines 539, 570, and 592 filter ``sym.module.lower() != mod_name``, dropping
         symbols re-exported by ``tomlf_type`` from ``tomlf_type_table`` / ``tomlf_type_value``.
      2. ``gfortran_mod_to_fortran_stub`` reads only ``top[2]`` (named generics) and ignores
         ``top[0]`` (intrinsic operator interfaces such as ``operator(==)``).
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

BASE_MOD_SRC = """\
module reexp_base
  implicit none
  private
  public :: item_t, make_item
  type :: item_t
    integer :: val = 0
  end type item_t
contains
  subroutine make_item(x)
    type(item_t), intent(out) :: x
    x%val = 42
  end subroutine make_item
end module reexp_base
"""

FACADE_MOD_SRC = """\
module reexp_facade
  use reexp_base, only : item_t, make_item
  implicit none
  private
  public :: item_t, make_item
end module reexp_facade
"""

REEXP_CONSUMER_SRC = """\
module reexp_consumer
  use reexp_facade, only : item_t, make_item
  implicit none
contains
  subroutine run_it(x)
    type(item_t), intent(out) :: x
    call make_item(x)
  end subroutine run_it
end module reexp_consumer
"""

OP_MOD_SRC = """\
module op_mod
  implicit none
  private
  public :: val_t, operator(==)
  type :: val_t
    integer :: n = 0
  end type val_t
  interface operator(==)
    module procedure :: eq_val
  end interface operator(==)
contains
  pure function eq_val(lhs, rhs) result(same)
    type(val_t), intent(in) :: lhs, rhs
    logical :: same
    same = lhs%n == rhs%n
  end function eq_val
end module op_mod
"""

OP_CONSUMER_SRC = """\
module op_consumer
  use op_mod, only : val_t, operator(==)
  implicit none
contains
  function is_same(a, b) result(res)
    type(val_t), intent(in) :: a, b
    logical :: res
    res = (a == b)
  end function is_same
end module op_consumer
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


def test_prebuilt_mod_stub_preserves_reexports(tmp_path: Path) -> None:
    """USE ... ONLY of entities re-exported by a prebuilt .mod must not fail as PRIVATE/missing."""
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required to generate prebuilt .mod fixtures")

    inc_dir = tmp_path / "inc"
    inc_dir.mkdir(parents=True, exist_ok=True)
    for name, src in (("reexp_base.f90", BASE_MOD_SRC), ("reexp_facade.f90", FACADE_MOD_SRC)):
        path = tmp_path / name
        path.write_text(src, encoding="utf-8")
        subprocess.run(
            [gfortran, "-fsyntax-only", f"-J{inc_dir}", str(path)],
            check=True,
        )
        path.unlink()
    assert (inc_dir / "reexp_base.mod").is_file()
    assert (inc_dir / "reexp_facade.mod").is_file()

    consumer = tmp_path / "reexp_consumer.f90"
    consumer.write_text(REEXP_CONSUMER_SRC, encoding="utf-8")
    parsed = parse_source_file(consumer, include_dirs=[str(inc_dir)])
    assert parsed["status"] == "ok", parsed.get("errors")

    res = create_full_pipeline().run(
        _make_ctx(inc_dir), {"step": "parse", "files": [parsed]}, fail_fast=False,
    )
    priv_errs = [
        d for d in res.diagnostics.errors()
        if "is PRIVATE or missing in MODULE 'reexp_facade'" in (d.message or "")
    ]
    assert not priv_errs, [str(d) for d in priv_errs]


def test_prebuilt_mod_stub_preserves_operator_interface(tmp_path: Path) -> None:
    """USE ... ONLY of operator(==) exported by a prebuilt .mod must not fail as PRIVATE/missing."""
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required to generate prebuilt .mod fixtures")

    inc_dir = tmp_path / "inc"
    inc_dir.mkdir(parents=True, exist_ok=True)
    op_src = tmp_path / "op_mod.f90"
    op_src.write_text(OP_MOD_SRC, encoding="utf-8")
    subprocess.run(
        [gfortran, "-fsyntax-only", f"-J{inc_dir}", str(op_src)],
        check=True,
    )
    op_src.unlink()
    assert (inc_dir / "op_mod.mod").is_file()

    consumer = tmp_path / "op_consumer.f90"
    consumer.write_text(OP_CONSUMER_SRC, encoding="utf-8")
    parsed = parse_source_file(consumer, include_dirs=[str(inc_dir)])
    assert parsed["status"] == "ok", parsed.get("errors")

    res = create_full_pipeline().run(
        _make_ctx(inc_dir), {"step": "parse", "files": [parsed]}, fail_fast=False,
    )
    priv_errs = [
        d for d in res.diagnostics.errors()
        if "is PRIVATE or missing in MODULE 'op_mod'" in (d.message or "")
    ]
    assert not priv_errs, [str(d) for d in priv_errs]
