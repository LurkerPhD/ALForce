subroutine sub
  use mod, only: ep, isolid, te
  implicit none
  integer :: i
  ep%a = 7
  ep%b = 8
  isolid(1) = 42
  te(1,1) = 3.5d0
end subroutine sub
