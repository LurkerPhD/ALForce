"""Public derived-type implied-shape PARAMETER array emitted as ``T name[0]``.

Provenance:
  - build_dftbplus/origin_release/build/src/dftbp/common/unitconversion.f90
    (lines 78-252: 16 public ``type(TUnit), parameter :: ...(*) = [...]`` arrays)
  - Sibling: build_dftbplus/origin_release/build/src/dftbp/dftbplus/oldcompat.f90
    (line 30: ``public :: versionMaps``; line 79 of ``oldcompat.cpp`` emits
    ``tversionmap F2C_ABI_MODULE(dftbp_dftbplus_oldcompat, versionmaps)[0] = {...};``)
  - Non-reproducing contrast: ``src/dftbp/dftb/dispuffdata.f90:36``
    (``database(*)`` is module-private and not referenced from another file, so
    ``local_mod_param_array_eids`` keeps it local and emits
    ``static f2c::array<tuff> database = {...};``).
  - g++ error (build_dftbplus/f2c_log/baseline.log):
    ``src/dftbp/common/unitconversion.cpp:24:596: error: too many initializers for 'tunit [0]'``
    (and lines 25-39 for the remaining 15 public arrays).
  - Root cause: ``src/alforce/passes/_solve_decls.py:883-913`` populates
    ``implied_param_shape`` only when ``evaluator.eval_const_under_guard(...)``
    returns a ``ConstArrayValue``. For derived-type array constructors
    (``[TUnit(...), ...]``), derived-type constants are evaluated by
    ``_eval_derived_const_under_guard`` as ``_ConstStructArray``
    (``src/alforce/passes/_const_derived.py:581-601``), so ``implied_param_shape``
    stays ``None`` and ``upper_value`` remains ``MISSING``. When another file
    references the public module parameter array (excluding it from
    ``local_mod_param_array_eids`` in ``src/alforce/lowering/_expr_helpers.py:442``),
    ALForce emits ``extern tunit F2C_ABI_MODULE(..., lengthunits)[0];`` in the
    header and ``tunit F2C_ABI_MODULE(..., lengthunits)[0] = {...};`` in the
    ``.cpp``, which g++ rejects with ``too many initializers for 'tunit [0]'``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_MODULE_SOURCE = """\
module gap_unit_conv_m
  implicit none
  private
  public :: TUnit, lengthUnits

  type :: TUnit
    character(len=20) :: name
    real(8) :: conversionFact = 1.0d0
    logical :: invertValue = .false.
  end type TUnit

  type(TUnit), parameter :: lengthUnits(*) = [ &
      TUnit("angstrom            ", 1.8897259885789233d0), &
      TUnit("bohr                ", 1.0d0), &
      TUnit("nm                  ", 2.0d0, invertValue=.true.)]
end module gap_unit_conv_m
"""

_CONSUMER_SOURCE = """\
program gap_unit_conv_use
  use gap_unit_conv_m, only : lengthUnits
  implicit none
  if (size(lengthUnits) /= 3) stop 1
  if (abs(lengthUnits(1)%conversionFact - 1.8897259885789233d0) > 1.0d-12) stop 2
  if (.not. lengthUnits(3)%invertValue) stop 3
  print *, "PASS"
end program gap_unit_conv_use
"""


def test_public_derived_implied_shape_param_array_compiles(tmp_path: Path) -> None:
    mod_src = tmp_path / "gap_unit_conv_m.f90"
    use_src = tmp_path / "gap_unit_conv_use.f90"
    mod_src.write_text(_MODULE_SOURCE, encoding="utf-8")
    use_src.write_text(_CONSUMER_SOURCE, encoding="utf-8")

    ref_exe = tmp_path / "gap_unit_conv_ref"
    fc_build = subprocess.run(
        [
            "gfortran", "-J", str(tmp_path),
            str(mod_src), str(use_src), "-o", str(ref_exe),
        ],
        capture_output=True, text=True,
    )
    assert fc_build.returncode == 0, fc_build.stderr
    fc_run = subprocess.run([str(ref_exe)], capture_output=True, text=True)
    assert fc_run.returncode == 0, fc_run.stderr
    assert "PASS" in fc_run.stdout

    ctx, result, _ = _run_bound_pipeline(mod_src, extra_sources=(use_src,))
    assert result.ok, [d.message for d in result.diagnostics.errors()]

    mod_emitted = ctx._emitted[str(mod_src)]
    use_emitted = ctx._emitted[str(use_src)]
    mod_hdr = tmp_path / "gap_unit_conv_m.h"
    mod_cpp = tmp_path / "gap_unit_conv_m.cpp"
    use_hdr = tmp_path / "gap_unit_conv_use.h"
    use_cpp = tmp_path / "gap_unit_conv_use.cpp"
    mod_hdr.write_text(mod_emitted["h"], encoding="utf-8")
    mod_cpp.write_text(mod_emitted["cpp"], encoding="utf-8")
    use_hdr.write_text(use_emitted["h"], encoding="utf-8")
    use_cpp.write_text(use_emitted["cpp"], encoding="utf-8")

    cxx_mod = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-iquote{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(mod_cpp),
            "-o", str(tmp_path / "gap_unit_conv_m.o"),
        ],
        capture_output=True, text=True,
    )
    assert cxx_mod.returncode == 0, cxx_mod.stderr

    cxx_use = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-iquote{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(use_cpp),
            "-o", str(tmp_path / "gap_unit_conv_use.o"),
        ],
        capture_output=True, text=True,
    )
    assert cxx_use.returncode == 0, cxx_use.stderr
