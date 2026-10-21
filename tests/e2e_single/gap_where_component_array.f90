! ------------------------------------------------------------------------
! WHERE whose body denotes a whole-array COMPONENT (``y%at%i``): the
! component is per-POSITION like a whole-array name, so the body assigns its
! k-th element — never the whole component at every selected position.
!
! The same shape nested through two levels, so the component's own
! subscripts (``y(1)%at(1)%i``) must survive the element-wise rewrite.
! ------------------------------------------------------------------------

program where_component_array
  implicit none
  type :: inner
    integer, allocatable :: i(:)
  end type inner
  type :: outer
    type(inner), allocatable :: at(:)
  end type outer
  type(outer) :: y(1)
  integer :: j, k

  allocate(y(1)%at(1))
  allocate(y(1)%at(1)%i(4))
  y(1)%at(1)%i = [1, 5, 3, 7]

  ! Per-position: only the elements ABOVE 2 become 0.
  where (y(1)%at(1)%i > 2) y(1)%at(1)%i = 0
  print *, y(1)%at(1)%i

  ! The mask is evaluated before any element is written.
  where (y(1)%at(1)%i < 300) y(1)%at(1)%i = y(1)%at(1)%i + 10
  print *, y(1)%at(1)%i

  ! A FORALL over the same nested designator.
  forall (k = 1:4, y(1)%at(1)%i(k) > 9) y(1)%at(1)%i(k) = y(1)%at(1)%i(k) - 1
  print *, y(1)%at(1)%i
  do j = 1, 4
     print *, y(1)%at(1)%i(j)
  end do
end program where_component_array
