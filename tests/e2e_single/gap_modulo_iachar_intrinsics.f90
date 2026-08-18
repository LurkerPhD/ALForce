! gap_modulo_iachar_intrinsics — MODULO(a,b) (mathematical modulo, always
! positive) and IACHAR(c) (ASCII code of a character) are standard
! intrinsics missing from FORTRAN_INTRINSIC_TO_C, so ast_to_hir marks them
! is_intrinsic=False and the H008 gate flags the calls as untyped
! expressions -> conversion fails.
!
! Source: MYSTRAN GET_GRID_6X6_MASS.f90 / BD_RSPLINE.f90 (modulo),
! FMT_I8_RJ.f90 / LOADE.f90 (iachar).
!
! Fortran:   PASS (prints 2 then 97 then PASS)
! deepf2c:   FAIL (H008: untyped HirFunctionCall 'modulo'/'iachar')
program gap_modulo_iachar_intrinsics
  implicit none
  integer :: m
  character :: c
  m = modulo(7, 5)     ! 2
  c = achar(97)
  print *, m, iachar(c)
  print *, 'PASS'
end program
