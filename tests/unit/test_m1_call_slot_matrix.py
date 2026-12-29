"""W2-M1 call-slot orthogonal matrix tests: manifest invariants, invalid diagnostics, and supported baselines."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from tests.unit.m1_call_slot_matrix import (
    VALID_BUCKETS,
    build_m1_manifest,
)
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = Path(__file__).with_name("m1_call_slot_manifest.json")

_SUPPORTED_DRIVERS: dict[str, tuple[tuple[str, ...], str]] = {
    "m1_driver_scalars": (
        (
            "m1_s01_lvalue_scalar_byref_req",
            "m1_s02_rvalue_paren_scalar_byref_req",
            "m1_s03_scalar_byvalue_bindc_and_fortran",
        ),
        """\
module m1_scalars_mod
  use iso_c_binding, only: c_int
  implicit none
contains
  subroutine inc_ref(x)
    integer, intent(inout) :: x
    x = x + 5
  end subroutine inc_ref

  subroutine show_in_ref(x, flag)
    integer, intent(in) :: x
    logical, intent(in) :: flag
    print '(A,I0,1X,L1)', 'm1_s02:', x, flag
  end subroutine show_in_ref

  subroutine byval_fortran(x)
    integer, value :: x
    x = x + 100
    print '(A,I0)', 'm1_s03_f:', x
  end subroutine byval_fortran

  subroutine byval_bindc(x) bind(c, name='m1_s03_byval_bindc')
    integer(c_int), value :: x
    x = x + 200
    print '(A,I0)', 'm1_s03_c:', x
  end subroutine byval_bindc
end module m1_scalars_mod

program m1_driver_scalars
  use m1_scalars_mod
  use iso_c_binding, only: c_int
  implicit none
  integer :: a
  integer(c_int) :: b
  a = 10
  call inc_ref(a)
  print '(A,I0)', 'm1_s01:', a
  call show_in_ref((a + 2), (a > 12))
  call byval_fortran(a)
  b = 7_c_int
  call byval_bindc(b)
  print '(A,I0,1X,I0)', 'm1_s03_after:', a, b
end program m1_driver_scalars
""",
    ),
    "m1_driver_arrays": (
        (
            "m1_s04_noncontig_section_byref_copyinout",
            "m1_s05_contig_array_to_assumed_shape_desc",
            "m1_s06_alloc_arr_opt_contiguous_desc",
            "m1_s07_ptr_arr_opt_inout_explicit_and_desc",
        ),
        """\
module m1_arrays_mod
  implicit none
contains
  subroutine add_expl(x)
    integer, intent(inout) :: x(3)
    x = x + 1
  end subroutine add_expl

  subroutine sum_desc(x, total)
    integer, intent(in) :: x(:)
    integer, intent(out) :: total
    total = sum(x)
  end subroutine sum_desc

  subroutine opt_contig(x, tag)
    integer, optional, contiguous, intent(inout) :: x(:)
    character(len=*), intent(in) :: tag
    if (present(x)) then
      x = x * 2
      print '(A,3(1X,I0))', tag, x
    else
      print '(A,A)', tag, ' ABSENT'
    end if
  end subroutine opt_contig

  subroutine opt_expl_inout(x, tag)
    integer, optional, intent(inout) :: x(3)
    character(len=*), intent(in) :: tag
    if (present(x)) then
      x = x + 10
      print '(A,3(1X,I0))', tag, x
    else
      print '(A,A)', tag, ' ABSENT'
    end if
  end subroutine opt_expl_inout

  subroutine opt_desc_inout(x, tag)
    integer, optional, intent(inout) :: x(:)
    character(len=*), intent(in) :: tag
    if (present(x)) then
      x = x + 100
      print '(A,3(1X,I0))', tag, x
    else
      print '(A,A)', tag, ' ABSENT'
    end if
  end subroutine opt_desc_inout
end module m1_arrays_mod

program m1_driver_arrays
  use m1_arrays_mod
  implicit none
  integer, target :: base(6)
  integer, allocatable :: a(:)
  integer, pointer :: p(:) => null()
  integer :: tot

  base = [1, 2, 3, 4, 5, 6]
  call add_expl(base(1:6:2))
  print '(A,6(1X,I0))', 'm1_s04:', base

  call sum_desc(base, tot)
  print '(A,I0)', 'm1_s05:', tot

  call opt_contig(a, 'm1_s06_unalloc:')
  allocate(a(3))
  a = [3, 4, 5]
  call opt_contig(a, 'm1_s06_alloc:')

  call opt_expl_inout(p, 'm1_s07_e_null:')
  call opt_desc_inout(p, 'm1_s07_d_null:')
  p => base(1:6:2)
  call opt_expl_inout(p, 'm1_s07_e_assoc:')
  call opt_desc_inout(p, 'm1_s07_d_assoc:')
  print '(A,6(1X,I0))', 'm1_s07_base:', base
end program m1_driver_arrays
""",
    ),
    "m1_driver_optional_fwd": (
        (
            "m1_s08_opt_fwd_char_scalar_to_value",
            "m1_s09_opt_fwd_alloc_and_ptr_arr",
            "m1_s10_opt_fwd_char_arr_expl_to_assumed",
            "m1_s11_absent_optional_all_passing_kinds",
            "m1_s16_alloc_scalar_to_assumed_rank_opt",
        ),
        """\
module m1_opt_fwd_mod
  implicit none
contains
  subroutine inner_char_val(c)
    character(len=1), optional, value :: c
    if (present(c)) then
      print '(A,A)', 'm1_s08:', c
    else
      print '(A)', 'm1_s08:ABSENT'
    end if
  end subroutine inner_char_val

  subroutine outer_char_val(c)
    character(len=1), optional, intent(in) :: c
    call inner_char_val(c)
  end subroutine outer_char_val

  subroutine inner_arr_expl(y)
    integer, optional, intent(in) :: y(3)
    if (present(y)) then
      print '(A,3(1X,I0))', 'm1_s09_e:', y
    else
      print '(A)', 'm1_s09_e:ABSENT'
    end if
  end subroutine inner_arr_expl

  subroutine inner_arr_desc(y)
    integer, optional, intent(in) :: y(:)
    if (present(y)) then
      print '(A,3(1X,I0))', 'm1_s09_d:', y
    else
      print '(A)', 'm1_s09_d:ABSENT'
    end if
  end subroutine inner_arr_desc

  subroutine outer_alloc_arr(x)
    integer, optional, allocatable, intent(in) :: x(:)
    call inner_arr_expl(x)
    call inner_arr_desc(x)
  end subroutine outer_alloc_arr

  subroutine inner_char_desc(y)
    character(len=*), optional, intent(in) :: y(:)
    if (present(y)) then
      print '(A,I0,1X,I0,1X,A,1X,A)', 'm1_s10:', len(y), size(y), y(1), y(2)
    else
      print '(A)', 'm1_s10:ABSENT'
    end if
  end subroutine inner_char_desc

  subroutine outer_char_expl(x)
    character(len=4), optional, intent(in) :: x(2)
    call inner_char_desc(x)
  end subroutine outer_char_expl

  subroutine absent_sink(a, b, c, d)
    integer, optional, intent(in) :: a
    integer, optional, value :: b
    integer, optional, intent(in) :: c(:)
    character(len=:), optional, allocatable, intent(in) :: d
    print '(A,4(1X,L1))', 'm1_s11:', present(a), present(b), present(c), present(d)
  end subroutine absent_sink

  subroutine opt_assumed_rank(x)
    integer, optional, intent(in) :: x(..)
    if (present(x)) then
      print '(A,I0)', 'm1_s16:PRESENT:', rank(x)
    else
      print '(A)', 'm1_s16:ABSENT'
    end if
  end subroutine opt_assumed_rank
end module m1_opt_fwd_mod

program m1_driver_optional_fwd
  use m1_opt_fwd_mod
  implicit none
  character(len=1) :: ch
  integer, allocatable :: a(:), s
  character(len=4) :: ca(2)

  ch = 'Q'
  call outer_char_val()
  call outer_char_val(ch)

  call outer_alloc_arr()
  call outer_alloc_arr(a)
  allocate(a(3))
  a = [7, 8, 9]
  call outer_alloc_arr(a)

  ca = ['abcd', 'efgh']
  call outer_char_expl()
  call outer_char_expl(ca)

  call absent_sink()

  call opt_assumed_rank(s)
  allocate(s)
  s = 5
  call opt_assumed_rank(s)
end program m1_driver_optional_fwd
""",
    ),
    "m1_driver_char_ptr_proc": (
        (
            "m1_s12_char_substring_scalar_and_array_copyinout",
            "m1_s13_deferred_alloc_char_scalar_req_and_opt",
            "m1_s14_pointer_comp_to_pointer_dummy",
            "m1_s15_proc_actual_and_null_ptr",
        ),
        """\
module m1_char_ptr_proc_mod
  implicit none
  type :: box_t
    integer, pointer :: p(:) => null()
  end type box_t
contains
  subroutine edit_scalar_sub(s)
    character(len=*), intent(inout) :: s
    s = 'XY'
  end subroutine edit_scalar_sub

  subroutine edit_arr_sub(s)
    character(len=*), intent(inout) :: s(2)
    s(1) = 'AA'
    s(2) = 'BB'
  end subroutine edit_arr_sub

  subroutine set_deferred_char(s, opt_s)
    character(len=:), allocatable, intent(inout) :: s
    character(len=:), allocatable, optional, intent(inout) :: opt_s
    s = 'hello'
    if (present(opt_s)) then
      opt_s = 'world!'
    end if
  end subroutine set_deferred_char

  subroutine touch_ptr_dummy(p)
    integer, pointer, intent(inout) :: p(:)
    p = p + 3
  end subroutine touch_ptr_dummy

  integer function double_it(x)
    integer, intent(in) :: x
    double_it = x * 2
  end function double_it

  subroutine apply_fn(fn, x, out_v)
    interface
      integer function fn(v)
        integer, intent(in) :: v
      end function fn
    end interface
    integer, intent(in) :: x
    integer, intent(out) :: out_v
    out_v = fn(x)
  end subroutine apply_fn

  subroutine check_null_ptr(p)
    integer, pointer, optional, intent(in) :: p(:)
    if (present(p)) then
      print '(A,L1)', 'm1_s15_null:', associated(p)
    else
      print '(A)', 'm1_s15_null:ABSENT'
    end if
  end subroutine check_null_ptr
end module m1_char_ptr_proc_mod

program m1_driver_char_ptr_proc
  use m1_char_ptr_proc_mod
  implicit none
  character(len=4) :: sc, arr(2)
  character(len=:), allocatable :: ds1, ds2
  integer, target :: raw(4)
  type(box_t) :: bx
  integer :: r

  sc = '1234'
  call edit_scalar_sub(sc(2:3))
  arr = ['1234', '5678']
  call edit_arr_sub(arr(:)(2:3))
  print '(A,A,1X,A,1X,A)', 'm1_s12:', sc, arr(1), arr(2)

  call set_deferred_char(ds1)
  call set_deferred_char(ds1, ds2)
  print '(A,A,1X,A)', 'm1_s13:', ds1, ds2

  raw = [10, 20, 30, 40]
  bx%p => raw(1:4:2)
  call touch_ptr_dummy(bx%p)
  print '(A,4(1X,I0))', 'm1_s14:', raw

  call apply_fn(double_it, 21, r)
  print '(A,I0)', 'm1_s15_proc:', r
  call check_null_ptr(null())
end program m1_driver_char_ptr_proc
""",
    ),
}

_INVALID_CASES: tuple[tuple[str, str, str], ...] = (
    (
        "m1_inv01_missing_required_arg",
        """\
module m1_inv1
contains
  subroutine s(a, b)
    integer, intent(in) :: a, b
  end subroutine
end module
program p
  use m1_inv1
  call s(1)
end program
""",
        "missing required argument 'b'",
    ),
    (
        "m1_inv02_unknown_keyword_arg",
        """\
module m1_inv2
contains
  subroutine s(a)
    integer, intent(in) :: a
  end subroutine
end module
program p
  use m1_inv2
  call s(nosuch=1)
end program
""",
        "unknown keyword 'nosuch'",
    ),
    (
        "m1_inv03_duplicate_keyword_arg",
        """\
module m1_inv3
contains
  subroutine s(a, b)
    integer, intent(in) :: a, b
  end subroutine
end module
program p
  use m1_inv3
  call s(a=1, a=2)
end program
""",
        "duplicate actual argument",
    ),
    (
        "m1_inv04_too_many_actual_args",
        """\
module m1_inv4
contains
  subroutine s(a)
    integer, intent(in) :: a
  end subroutine
end module
program p
  use m1_inv4
  call s(1, 2, 3)
end program
""",
        "too many actual arguments",
    ),
    (
        "m1_inv05_value_conflicts_with_intent_out",
        """\
module m1_inv5
contains
  subroutine s(a)
    integer, value, intent(out) :: a
    a = 1
  end subroutine
end module
program p
  use m1_inv5
  integer :: x
  call s(x)
end program
""",
        "VALUE conflicts with INTENT(OUT)",
    ),
)


def test_m1_manifest_deterministic_and_four_buckets() -> None:
    """Manifest generator is deterministic, matches checked-in JSON, and classifies all 4 buckets cleanly."""
    manifest = build_m1_manifest()
    on_disk = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert manifest == on_disk, (
        "m1_call_slot_manifest.json is out of sync with m1_call_slot_matrix.py; "
        "regenerate via `PYTHONPATH=src python3 tests/unit/m1_call_slot_matrix.py`"
    )

    entries = manifest["entries"]
    assert isinstance(entries, list) and len(entries) >= 35
    seen_ids: set[str] = set()
    for entry in entries:
        cid = entry["cell_id"]
        assert cid not in seen_ids, f"duplicate cell_id: {cid}"
        seen_ids.add(cid)
        assert entry["bucket"] in VALID_BUCKETS
        assert entry["rationale"].strip(), f"empty rationale for {cid}"
        if entry["bucket"] != "N/A":
            assert entry["test_ref"].strip(), f"missing test_ref for {cid}"

    counts = manifest["counts"]
    assert isinstance(counts, dict)
    assert counts["supported"] >= 16
    assert counts["invalid"] == len(_INVALID_CASES)
    assert counts["N/A"] >= 15


@pytest.mark.parametrize("cell_id,source,expected_substr", _INVALID_CASES, ids=[c[0] for c in _INVALID_CASES])
def test_m1_invalid_call_slot_rejected(
    tmp_path: Path, cell_id: str, source: str, expected_substr: str
) -> None:
    """Illegal Fortran call-slot combinations are rejected with explicit semantic diagnostics."""
    f90 = tmp_path / f"{cell_id}.f90"
    f90.write_text(source, encoding="utf-8")
    _, result, _ = _run_bound_pipeline(f90, fail_fast=False)
    assert not result.ok, f"{cell_id} unexpectedly passed semantic validation"
    msgs = [d.message for d in result.diagnostics.errors()]
    assert any(expected_substr in m for m in msgs), f"{cell_id}: expected {expected_substr!r} in {msgs}"


@pytest.mark.parametrize("driver_name", list(_SUPPORTED_DRIVERS.keys()))
def test_m1_supported_baseline_matches_gfortran(tmp_path: Path, driver_name: str) -> None:
    """Supported baseline call-slot matrix cells match native gfortran output under ASan."""
    _cell_ids, source = _SUPPORTED_DRIVERS[driver_name]
    f90 = tmp_path / f"{driver_name}.f90"
    f90.write_text(source, encoding="utf-8")

    # 1. Native gfortran reference
    gf_exe = tmp_path / f"{driver_name}_gf"
    gf_comp = subprocess.run(
        ["gfortran", "-O2", "-J", str(tmp_path), str(f90), "-o", str(gf_exe)],
        capture_output=True,
        text=True,
    )
    assert gf_comp.returncode == 0, gf_comp.stderr
    gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True)
    assert gf_run.returncode == 0, gf_run.stderr

    # 2. ALForce transpile + compile + run under ASan+UBSan
    ctx, result, _ = _run_bound_pipeline(f90, fail_fast=True)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(f90)]
    (tmp_path / f"{driver_name}.h").write_text(emitted["h"], encoding="utf-8")
    cpp = tmp_path / f"{driver_name}.cpp"
    cpp.write_text(emitted["cpp"], encoding="utf-8")

    cxx_exe = tmp_path / f"{driver_name}_cxx"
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
    assert cxx_comp.returncode == 0, f"{cxx_comp.stderr}\n{emitted['cpp']}"

    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0")
    cxx_run = subprocess.run([str(cxx_exe)], capture_output=True, text=True, env=env)
    assert cxx_run.returncode == 0, f"stderr:\n{cxx_run.stderr}\ncpp:\n{emitted['cpp']}"
    assert cxx_run.stderr == "", cxx_run.stderr
    assert cxx_run.stdout == gf_run.stdout
