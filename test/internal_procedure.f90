! Internal procedures (CONTAINS in main program or subroutine)
program test_internal_procedure
  implicit none
  real :: x, y

  x = 3.0
  y = 4.0

  ! Call internal function
  write(6, '(f6.2)') hypotenuse(x, y)

  ! Call internal subroutine
  call swap(x, y)
  write(6, '(2f5.1)') x, y

contains

  ! Internal function (has access to host's variables if needed)
  real function hypotenuse(a, b)
    real, intent(in) :: a, b
    hypotenuse = sqrt(a*a + b*b)
  end function hypotenuse

  ! Internal subroutine
  subroutine swap(a, b)
    real, intent(inout) :: a, b
    real :: tmp
    tmp = a
    a = b
    b = tmp
  end subroutine swap

end program test_internal_procedure
