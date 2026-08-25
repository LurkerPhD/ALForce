! Converted subroutine: reads the zero-based module array IBIT(0:15).
! deepf2c's cross-file module-array lowering emits `ibit[(6 - 1)]` against
! the plain C array (which stores IBIT(0) at index 0), so IBIT(6)=64 is
! read as ibit[5]=32 → IAND(64,32)=0 instead of 64.
!   Fortran: R= 64, POSITIVE
!   deepf2c: R= 0 , ZERO     (DIFF)
subroutine sub(x)
  use ibit_mod
  implicit none
  integer, intent(in) :: x
  integer :: r
  r = iand(x, ibit(6))
  print *, 'R=', r
  if (r > 0) then
    print *, 'POSITIVE'
  else
    print *, 'ZERO'
  end if
end subroutine sub
