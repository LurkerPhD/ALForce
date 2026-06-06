! Derived TYPE (user-defined type)
module types_mod
  implicit none

  ! Simple derived type
  type :: point
    real :: x, y
  end type point

  ! Derived type with initialization
  type :: point3d
    real :: x = 0.0, y = 0.0, z = 0.0
  end type point3d

  ! Derived type with INTEGER component
  type :: named_point
    real :: x, y
    integer :: id
  end type named_point

contains

  function distance(p1, p2) result(d)
    type(point), intent(in) :: p1, p2
    real :: d
    d = sqrt((p1%x - p2%x)**2 + (p1%y - p2%y)**2)
  end function distance

  subroutine print_point(p)
    type(point), intent(in) :: p
    write(6, '(2f6.1)') p%x, p%y
  end subroutine print_point

end module types_mod

program test_derived_type
  use types_mod
  implicit none

  ! Declare and assign
  type(point) :: p1, p2
  type(point3d) :: p3d
  type(named_point) :: np

  p1%x = 0.0
  p1%y = 0.0
  p2 = point(3.0, 4.0)

  call print_point(p2)
  write(6, '(f6.2)') distance(p1, p2)

  ! Default-initialized type
  write(6, '(3f6.1)') p3d%x, p3d%y, p3d%z

  ! Type with mixed components
  np%x = 1.0
  np%y = 2.0
  np%id = 42
  write(6, '(2f5.1, i3)') np%x, np%y, np%id

  ! Array of derived type
  type(point) :: pts(3)
  do i=1,3
    pts(i) = point(real(i), real(i*2))
  enddo
  do i=1,3
    write(6, '(2f5.1)') pts(i)%x, pts(i)%y
  enddo
end program test_derived_type
