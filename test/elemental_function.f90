! ELEMENTAL function (scalar function that extends to arrays)
module elem_mod
  implicit none
contains

  ! ELEMENTAL: operates element-wise when given arrays
  elemental real function elem_square(x)
    real, intent(in) :: x
    elem_square = x * x
  end function elem_square

  elemental real function elem_clamp(x, lo, hi)
    real, intent(in) :: x, lo, hi
    elem_clamp = max(lo, min(x, hi))
  end function elem_clamp

  ! ELEMENTAL with multiple arguments
  elemental real function elem_weighted(a, b, w)
    real, intent(in) :: a, b, w
    elem_weighted = w*a + (1.0-w)*b
  end function elem_weighted

end module elem_mod

program test_elemental
  use elem_mod
  implicit none
  real :: a(5)
  real :: x(3), y(3), z(3)

  ! Element-wise: works on scalar
  write(6, '(f6.1)') elem_square(3.0)

  ! Element-wise: works on array
  a = (/1.0, 2.0, 3.0, 4.0, 5.0/)
  write(6, '(5f6.1)') elem_square(a)

  ! Clamp with scalar bounds
  write(6, '(5f6.1)') elem_clamp(a, 2.0, 4.0)

  ! Multiple array arguments
  x = (/1.0, 2.0, 3.0/)
  y = (/10.0, 20.0, 30.0/)
  z = elem_weighted(x, y, 0.25)
  write(6, '(3f6.1)') z
end program test_elemental
