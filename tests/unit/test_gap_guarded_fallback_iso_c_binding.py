"""A module-local fallback guarded out by a per-file -D must not clash with
the name USE-associated from ISO_C_BINDING.

Origin: benchmark/029-netcdf-fortran/netcdf-fortran/fortran/module_netcdf_nc_data.F90
        lines 39 and 86-94:

            USE ISO_C_BINDING
            #ifndef HAVE_TS29113_SUPPORT
            ... Integer, Parameter :: C_PTRDIFF_T = C_INT32_T / C_INT64_T / C_INTPTR_T
            #endif

        consumed via netcdf_nc_interfaces (USE netcdf_nc_data) by nf_varsio.F90,
        nf_varmio.F90, nf_fortv2.F90 as ``Integer(C_PTRDIFF_T), ALLOCATABLE, TARGET``.
EDD stem: pres_temp_4D_wr (examples/F77/pres_temp_4D_wr.F, examples/F90/pres_temp_4D_wr.F90)

The corpus protocol compiles that file with -DHAVE_TS29113_SUPPORT, so the
fallback PARAMETER is preprocessed away and the only live ``c_ptrdiff_t`` is
the ISO_C_BINDING one.  gfortran accepts this.  ALForce reports, for the whole
program (so no .cpp is produced for any of the 80 parsed files):

    error[E_USE_AMBIGUOUS]: ambiguous USE reference to 'c_ptrdiff_t'
    error[E_CONFLICT]:      ambiguous USE reference to 'c_ptrdiff_t'
    error[E_UNBOUND]:       kind selector for 'x' is not covered/constant across guard

Why this is a unit case and not e2e: the -D arrives through the per-file
compile_commands.json.  Without the -D, gfortran itself rejects the fallback
(``Symbol 'c_ptrdiff_t' conflicts with symbol from module '__iso_c_binding'``),
so a macro-less single-file e2e case is not a valid Fortran reference.

Fortran reference (checked outside the suite with
``gfortran -cpp -DHAVE_TS29113_SUPPORT -J <tmp>``): exit 0, prints ``PASS ...``.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

DIRECT = """\
module m_data
  use iso_c_binding
  implicit none
#ifndef HAVE_TS29113_SUPPORT
  integer, parameter :: c_ptrdiff_t = c_intptr_t
#endif
end module m_data

program p
  use m_data
  implicit none
  integer(c_ptrdiff_t) :: x
  x = 42
  if (x /= 42) stop 1
  print '(A,I0)', 'PASS ', x
end program p
"""

# netcdf_nc_data -> netcdf_nc_interfaces -> nf_varsio shape: the fallback chain
# is nested (#if SIZEOF == 4 / == 8 / #else) inside the HAVE_TS29113_SUPPORT
# guard, the consumer is two USE hops away and declares an allocatable array
# of the kind.
M_DATA = """\
module m_data
  use iso_c_binding
  implicit none
#ifndef HAVE_TS29113_SUPPORT
#if (SIZEOF_PTRDIFF_T == 4)
  integer, parameter :: c_ptrdiff_t = c_int32_t
#elif (SIZEOF_PTRDIFF_T == 8)
  integer, parameter :: c_ptrdiff_t = c_int64_t
#else
  integer, parameter :: c_ptrdiff_t = c_intptr_t
#endif
#endif
end module m_data
"""

M_IFACE = """\
module m_iface
  use m_data
  implicit none
end module m_iface
"""

M_USER = """\
module m_user
  use m_iface
  implicit none
contains
  function fill_strides(n) result(s)
    integer, intent(in) :: n
    integer :: s
    integer(c_ptrdiff_t), allocatable, target :: cstrides(:)
    integer :: i
    allocate(cstrides(n))
    do i = 1, n
      cstrides(i) = i
    end do
    s = int(sum(cstrides))
    deallocate(cstrides)
  end function fill_strides
end module m_user

program main
  use m_user
  implicit none
  if (fill_strides(4) /= 10) stop 1
  print '(A,I0)', 'PASS ', fill_strides(4)
end program main
"""


def _transpile(tmp: Path, files: dict[str, str]):
    paths = []
    for name, body in files.items():
        p = tmp / name
        p.write_text(body)
        paths.append(p)
    cc = tmp / "cc.json"
    cc.write_text(json.dumps([
        {
            "directory": str(tmp),
            "file": p.name,
            "arguments": ["gfortran", "-cpp", "-DHAVE_TS29113_SUPPORT",
                          "-c", p.name, "-o", p.stem + ".o"],
        }
        for p in paths
    ]))
    out = tmp / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         *map(str, paths), "--to-step", "transpile", "-o", str(out),
         "--force", "--compile-commands", str(cc)],
        capture_output=True, text=True, timeout=600,
    )
    return r, out


def _assert_clean(r, out: Path, stems: list[str]) -> None:
    text = r.stdout + r.stderr
    assert r.returncode == 0, text[-1500:]
    assert "E_USE_AMBIGUOUS" not in text, text[-1500:]
    assert "ambiguous USE reference to 'c_ptrdiff_t'" not in text, text[-1500:]
    assert "E_UNBOUND" not in text, text[-1500:]
    for stem in stems:
        cpp = out / f"{stem}.cpp"
        assert cpp.exists() and cpp.stat().st_size > 0, f"{cpp} not produced:\n{text[-1500:]}"


def test_direct_use_guarded_c_ptrdiff_t_fallback_transpiles(tmp_path):
    r, out = _transpile(tmp_path, {"repro.F90": DIRECT})
    _assert_clean(r, out, ["repro"])


def test_transitive_use_nested_guarded_c_ptrdiff_t_fallback_transpiles(tmp_path):
    r, out = _transpile(tmp_path, {
        "m_data.F90": M_DATA,
        "m_iface.F90": M_IFACE,
        "m_user.F90": M_USER,
    })
    _assert_clean(r, out, ["m_data", "m_iface", "m_user"])
