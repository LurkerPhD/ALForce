"""Internal READ into a scalar ALLOCATABLE variable.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/app/main.f90:
    ``real(wp), allocatable :: charge`` ... ``read(arg, *, iostat=iostat) charge``
  - g++ error:
    ``io.h:3419:44: error: 'struct f2c::scalar_ptr<double>' has no member named 'capacity'``
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_io_read_scalar_alloc(arg, val, ios)
  implicit none
  character(len=*), intent(in) :: arg
  double precision, intent(out) :: val
  integer, intent(out) :: ios
  double precision, allocatable :: charge
  allocate(charge)
  read(arg, *, iostat=ios) charge
  val = charge
end subroutine gap_io_read_scalar_alloc
"""


def test_internal_read_scalar_allocatable_compiles_and_runs(tmp_path: Path) -> None:
    source = tmp_path / "gap_io_read_scalar_alloc.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-c", str(source),
            "-o", str(tmp_path / "gap_io_read_scalar_alloc_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_io_read_scalar_alloc.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_io_read_scalar_alloc.cpp"
    cpp.write_text(emitted["cpp"])
    driver = tmp_path / "driver.cpp"
    driver.write_text(
        '#include <cmath>\n'
        '#include "gap_io_read_scalar_alloc.h"\n'
        'int main() {\n'
        '    double v = 0.0; f2c_i4 ios = -1;\n'
        '    char buf[] = " 1.5";\n'
        '    gap_io_read_scalar_alloc_(buf, &v, &ios, 4);\n'
        '    return (ios == 0 && std::abs(v - 1.5) < 1e-12) ? 0 : 1;\n'
        '}\n'
    )
    exe = tmp_path / "test_exe"
    check = subprocess.run(
        [
            "g++", "-std=c++17",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), str(driver), "-o", str(exe),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
