! gap_zero_based_module_array_index_variant — native Fortran entry point.
! Initializes GRID(i,j) = 100*i + j so GRID(1,1) = 101, then calls the
! converted subroutine SUB.
program driver
  use gap_variant_mod
  implicit none
  integer :: i, j
  do i = 0, 2
    do j = -1, 3
      grid(i, j) = 100*i + j
    end do
  end do
  call sub
end program driver
