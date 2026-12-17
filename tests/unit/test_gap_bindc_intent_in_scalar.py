"""NetCDF-Fortran nf_var1io.F90:343, nf_put_var1_double.

The nc_put_var1_double interface from module_netcdf_nc_interfaces.F90
takes a double by address. Forwarding an INTENT(IN) dummy produced a
const double* actual for a double* parameter in nf_var1io.cpp:333.
"""

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


def test_forward_intent_in_scalar_to_bind_c(tmp_path):
    source = tmp_path / "forward.f90"
    source.write_text("""\
function forward(dval) result(status)
  use iso_c_binding, only: c_double, c_int
  implicit none
  real(c_double), intent(in) :: dval
  integer(c_int) :: status
  interface
    function put_scalar(op) bind(c)
      use iso_c_binding, only: c_double, c_int
      real(c_double), intent(in) :: op
      integer(c_int) :: put_scalar
    end function
  end interface
  status = put_scalar(dval)
end function
""")
    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    source.with_suffix(".h").write_text(emitted["h"])
    cpp = source.with_suffix(".cpp")
    cpp.write_text(emitted["cpp"])
    assert "put_scalar(" in emitted["cpp"]
    include = Path(__file__).resolve().parents[2] / "src" / "alforce"
    check = subprocess.run(
        ["g++", "-std=c++17", "-fsyntax-only", f"-I{include}", str(cpp)],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
