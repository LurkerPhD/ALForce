! MODULE basic test: module with data, types, and procedures
module my_math
  implicit none
  private
  public :: add, multiply, pi_value

  real, parameter :: pi_value = 3.14159265

contains

  function add(a, b) result(c)
    real, intent(in) :: a, b
    real :: c
    c = a + b
  end function add

  function multiply(a, b) result(c)
    real, intent(in) :: a, b
    real :: c
    c = a * b
  end function multiply

end module my_math

! Test program
program test_module
  use my_math
  real :: x, y

  x = 3.0
  y = 4.0
  write(6, '(f5.1)') add(x, y)
  write(6, '(f5.1)') multiply(x, y)
  write(6, '(f8.6)') pi_value
end program test_module
