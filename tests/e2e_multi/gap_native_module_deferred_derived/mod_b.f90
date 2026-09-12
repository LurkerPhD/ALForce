module mod_b
  use mod_t, only: pt
  implicit none
  type(pt), allocatable :: arr(:)
end module mod_b
