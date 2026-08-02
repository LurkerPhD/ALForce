! NEEDS_NO_IMPLICIT_SAVE
! PURE function
module pure_mod
  implicit none
contains

  ! PURE function: no side effects, can only call other PURE functions
  pure real function pure_square(x)
    real, intent(in) :: x
    pure_square = x * x
  end function pure_square

  pure integer function pure_add(a, b)
    integer, intent(in) :: a, b
    pure_add = a + b
  end function pure_add

  ! PURE with array argument
  pure function pure_normalize(v, n) result(w)
    integer, intent(in) :: n
    real, intent(in) :: v(n)
    real :: w(n)
    real :: s
    integer :: i
    s = 0.0
    do i=1,n
      s = s + v(i)*v(i)
    enddo
    s = sqrt(s)
    if (s /= 0.0) then
      do i=1,n
        w(i) = v(i) / s
      enddo
    else
      w = 0.0
    endif
  end function pure_normalize

end module pure_mod

program test_pure
  use pure_mod
  implicit none
  real :: v(3), w(3)

  write(6, '(f6.1)') pure_square(5.0)
  write(6, '(i3)') pure_add(10, 20)

  v = (/3.0, 4.0, 0.0/)
  w = pure_normalize(v, 3)
  write(6, '(3f6.3)') w
end program test_pure
