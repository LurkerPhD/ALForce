module mod
  implicit none
  type :: t1
     integer :: a
     integer :: b
  end type t1
  type(t1) :: ep
  integer :: isolid(6) = (/0, 0, -1, 0, 0, 0/)
  real(8) :: te(3,3)
end module mod
