! Mirrors ALLOCATE_L2_GOA_2: allocate the module allocatable array.
! deepf2c converts this to .cpp; the generated resize() writes the
! descriptor offset.
subroutine my_alloc(n)
  use mod_alloc_arr, only : iarr
  implicit none
  integer(4), intent(in) :: n
  allocate(iarr(n))
  iarr = 0
end subroutine my_alloc
