! gap_zero_based_module_array_index — native Fortran entry point.
! Initializes the zero-based array IBIT(I) = 2**I so IBIT(6) = 64, then
! calls the converted subroutine SUB.  SUB reads IBIT(6) via the module.
program driver
  use ibit_mod
  implicit none
  integer :: i
  do i = 0, 15
    ibit(i) = 2**i
  end do
  call sub(64)
end program driver
