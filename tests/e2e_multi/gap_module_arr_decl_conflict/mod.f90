module mod
  implicit none
  type :: t1
     integer :: a
     integer :: b
  end type t1
  type(t1) :: ep
  integer, allocatable :: grid(:,:)
end module mod
