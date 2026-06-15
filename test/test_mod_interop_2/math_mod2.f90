module math_mod2
  implicit none
contains

  subroutine add(a, b)
    integer, intent(inout) :: a, b
    a = a + b
  end subroutine add

  integer function multiply(x, y)
    integer, intent(in) :: x, y
    multiply = x * y
  end function multiply

end module math_mod2
