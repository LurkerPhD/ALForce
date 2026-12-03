module m7a_types_mod
  implicit none

  type :: vec2
    real :: x = 1.0
    real :: y = 2.0
  end type vec2

  type :: box
    integer :: id = 7
    type(vec2) :: origin
    real :: factor = 1.5
    integer :: grid(2, 2)
  end type box

contains

  function make_scaled_vec(v, s) result(out)
    type(vec2), intent(in) :: v
    real, intent(in) :: s
    type(vec2) :: out
    out = vec2(x=v%x * s, y=v%y * s)
  end function make_scaled_vec

  subroutine add_to_box(b, dx)
    type(box), intent(inout) :: b
    real, intent(in) :: dx
    b%origin%x = b%origin%x + dx
  end subroutine add_to_box

end module m7a_types_mod

program gap_branch_rebuild_derived_types
  use m7a_types_mod
  implicit none
  type(box) :: b
  type(vec2) :: pts(2), res
  integer :: i, j
  real :: sc

#ifdef USE_LARGE
  sc = 3.0
#else
  sc = 2.0
#endif

  b%id = 10
  b%origin = vec2(3.0, 4.0)
  do j = 1, 2
    do i = 1, 2
      b%grid(i, j) = i * 10 + j
    end do
  end do
  call add_to_box(b, 5.0)
  pts(1) = vec2(1.0, 2.0)
  pts(2) = make_scaled_vec(b%origin, sc)

  print *, b%id, b%origin%x, b%origin%y, b%factor
  print *, b%grid(1, 2), b%grid(2, 2)
  print *, pts(1)%x, pts(2)%x, pts(2)%y
  res = make_scaled_vec(pts(1), 3.0)
  print *, res%x, res%y
end program gap_branch_rebuild_derived_types
