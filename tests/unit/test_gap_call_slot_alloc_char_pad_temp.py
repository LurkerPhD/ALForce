"""Unit test for _call_slot.py:2217-2247 short ALLOCATABLE CHARACTER pad temp.

When `needs_char_pad_temp` triggers on an ALLOCATABLE fixed-length CHARACTER
scalar (`character(len=2), allocatable :: s` passed to `character(len=6) :: d`),
`_apply_char_pad_temp` previously emitted invalid `f2c::fstring<6>(s)` (no
constructor for `f2c::fortran_char`) AND left `eff_actual_is_descriptor=True`,
causing `_adapt_fortran_abi_arg` to emit `f2c::target_object(_f2c_arg_0_char)`
on the non-descriptor `fstring<6>` temporary.

Note: Passing a shorter character actual to a longer explicit-length dummy is a
legacy extension outside F2018 15.5.2.4 (gfortran reads past the 2-byte buffer),
so this test validates ALForce's space-padded temporary directly rather than
diffing gfortran's out-of-bounds read.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module m_gap_alloc_char_pad_temp
  implicit none
contains
  subroutine sub(d)
    character(len=6), intent(in) :: d
    print '(A,A,A,1X,I0)', '[', d, ']', len(d)
  end subroutine sub
end module m_gap_alloc_char_pad_temp

program gap_alloc_char_pad_temp
  use m_gap_alloc_char_pad_temp
  implicit none
  character(len=2), allocatable :: s
  allocate(s)
  s = 'Hi'
  call sub(s)
end program gap_alloc_char_pad_temp
"""


def test_alloc_short_char_pad_temp_compiles_and_pads(tmp_path: Path) -> None:
    f90 = tmp_path / "gap_alloc_char_pad_temp.f90"
    f90.write_text(_SOURCE, encoding="utf-8")

    ctx, result, _ = _run_bound_pipeline(f90, fail_fast=True)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(f90)]
    cpp_code = emitted["cpp"]

    assert "target_object(_f2c_arg_0_char)" not in cpp_code, (
        f"Stale descriptor flag emitted target_object on fstring pad temp:\n{cpp_code}"
    )

    (tmp_path / f"{f90.stem}.h").write_text(emitted["h"], encoding="utf-8")
    cpp = tmp_path / f"{f90.stem}.cpp"
    cpp.write_text(cpp_code, encoding="utf-8")

    cxx_exe = tmp_path / "cxx_asan"
    cxx_comp = subprocess.run(
        [
            "g++",
            "-std=c++17",
            "-O1",
            "-fsanitize=address,undefined",
            "-fno-omit-frame-pointer",
            "-fno-strict-aliasing",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp),
            "-o",
            str(cxx_exe),
        ],
        capture_output=True,
        text=True,
    )
    assert cxx_comp.returncode == 0, f"{cxx_comp.stderr}\n{cpp_code}"

    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0")
    cxx_run = subprocess.run([str(cxx_exe)], capture_output=True, text=True, env=env)
    assert cxx_run.returncode == 0, cxx_run.stderr
    assert cxx_run.stderr == "", cxx_run.stderr
    assert cxx_run.stdout.strip() == "[Hi    ] 6"
