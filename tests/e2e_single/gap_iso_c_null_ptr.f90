! gap_iso_c_null_ptr — C_NULL_PTR from the ISO_C_BINDING intrinsic module is
! not in INTRINSIC_MODULE_CONSTANTS, so H007 reports it unresolved and H008
! leaves the reference untyped.
!
! Source: MYSTRAN UTIL/UNIX_TIME.f03 (USE ISO_C_BINDING, ONLY: C_PTR,
! C_NULL_PTR, C_LONG; T = INT(C_TIME(C_NULL_PTR), LONG)).
!
! Fortran:   PASS (prints PASS; no crash)
! alforce:   FAIL (H007/H008 on c_null_ptr)
program gap_iso_c_null_ptr
  use, intrinsic :: iso_c_binding, only: c_null_ptr, c_ptr, c_int
  type(c_ptr) :: p
  integer(c_int) :: v
  p = c_null_ptr
  v = 1
  if (v == 1) print *, 'PASS'
end program
