! gap_achar_intrinsic — ACHAR(I) is a standard Fortran intrinsic (returns
! the character in position I of the ASCII collating sequence), but it is
! missing from FORTRAN_INTRINSIC_TO_C, so ast_to_hir marks it
! is_intrinsic=False and the H008 gate flags the call as an untyped
! expression -> conversion fails.
!
! Source: MYSTRAN LK1/L1A/CSHIFT.f90 (ACHAR(9)), UTIL/FMT_ES14_6.f90
! (ACHAR(ZERO_CHAR + ...)).
!
! Fortran:   PASS (prints a then newline then PASS)
! alforce:   FAIL (H008: untyped HirFunctionCall 'achar')
program gap_achar_intrinsic
  implicit none
  character :: c
  c = achar(97)
  print *, c
  print *, 'PASS'
end program
