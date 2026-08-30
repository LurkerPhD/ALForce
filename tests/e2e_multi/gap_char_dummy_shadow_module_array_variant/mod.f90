! gap_char_dummy_shadow_module_array — native-Fortran module defining an
! ALLOCATABLE CHARACTER array whose name is shadowed by a converted host's
! CONTAINS-internal dummy; also the external callee.  mod.f90 stays native
! Fortran (like MODEL_STUF in the MYSTRAN mixed build).
module gap_shadow_mod
  implicit none
  character(len=128), allocatable :: title(:)
contains
  subroutine callee(t)
    character(len=128), intent(in) :: t
    write(*, '(a)') 'CALLEE: ' // trim(t)
  end subroutine callee
end module gap_shadow_mod
