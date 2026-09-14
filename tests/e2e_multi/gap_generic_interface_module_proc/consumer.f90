! gap_generic_interface_module_proc — a converted caller reaching a generic
! interface's specific procedure through the generic NAME, in an expression
! that is not the whole right-hand side (`gen(j) + 1`).
subroutine consume(j, k)
  use gm
  implicit none
  integer, intent(in) :: j
  integer, intent(out) :: k
  k = gen(j) + 1
end subroutine consume
