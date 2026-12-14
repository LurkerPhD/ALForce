"""netCDF-Fortran fortran/nf_nc4.F90:2238-2285, mixed baseline.

One feature guard covers two complete external functions. When disabled,
neither wrapper may introduce a link dependency on the optional C API.
"""

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


def test_disabled_wrappers_link_without_optional_api(tmp_path):
    source = tmp_path / "wrappers.F90"
    source.write_text("""subroutine always_available()
end subroutine
#ifdef HAVE_NC_META_BLOCK_SIZE
function set_size(n) result(status)
  implicit none
  integer :: n, status
  interface
    integer(c_int) function nc_set_meta_block_size_ints(x) bind(c)
      use iso_c_binding
      integer(c_int), value :: x
    end function
  end interface
  status = nc_set_meta_block_size_ints(n)
end function

function get_size(n) result(status)
  implicit none
  integer :: n, status, x
  interface
    integer(c_int) function nc_get_meta_block_size_ints(x) bind(c)
      use iso_c_binding
      integer(c_int), intent(out) :: x
    end function
  end interface
  status = nc_get_meta_block_size_ints(x)
  if (status == 0) then
    n = x
  end if
end function
#endif
""")
    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    source.with_suffix(".h").write_text(emitted["h"])
    cpp = source.with_suffix(".cpp")
    cpp.write_text(emitted["cpp"] + "\nint main() { return 0; }\n")
    include = Path(__file__).resolve().parents[2] / "src" / "alforce"
    link = subprocess.run(
        ["g++", "-std=c++17", f"-I{include}", str(cpp), "-o", str(tmp_path / "app")],
        capture_output=True, text=True,
    )
    assert link.returncode == 0, link.stderr
