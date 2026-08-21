! gap_intent_in_char_var_arg — callee.f90
!
! Mirrors benchmarks/MYSTRAN/Source/LK9/L92/ONE_D_STRAIN_OUTPUTS.f90
! (same dummy list: three INTEGERs and two INTENT(IN) CHARACTER(1)s).
! Converted to C++ together with caller.f90, so its generated header
! declares `void*` parameters and caller.cpp includes it.
!
! Prints its CHARACTER dummies so the Fortran reference run has
! stdout output (self-check), and bumps NUM1 so the caller can
! verify the call actually happened.
subroutine gap_callee(size_allocated, num1, num_femap_rows, write_ogel, write_femap)
  implicit none
  integer, intent(in) :: size_allocated
  integer, intent(inout) :: num1
  integer, intent(in) :: num_femap_rows
  character(1), intent(in) :: write_ogel
  character(1), intent(in) :: write_femap
  print *, 'GAP_CALLEE:', write_ogel, write_femap, size_allocated, num_femap_rows
  num1 = num1 + 1
end subroutine gap_callee
