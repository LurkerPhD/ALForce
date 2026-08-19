! gap_iso_c_binding_kind — ISO_C_BINDING kind constants (C_INT, C_LONG, ...)
! are not in INTRINSIC_MODULE_KINDS, so a kind selector / INT(n, C_INT)
! leaves the name unresolved (H007) and the expression untyped (H008).
!
! Source: MYSTRAN MAIN/SET_BLAS_THREADS.F03 (USE ISO_C_BINDING, ONLY:
! C_INT; INTEGER(C_INT), VALUE :: N; INT(NTHREADS, C_INT)).
!
! Fortran:   PASS (prints 7)
! deepf2c:   FAIL (H007/H008 on c_int)
program gap_iso_c_binding_kind
  use, intrinsic :: iso_c_binding, only: c_int, c_long
  integer(c_int) :: v
  integer(c_long) :: w
  v = 7
  w = int(v, c_long)
  print *, w
end program
