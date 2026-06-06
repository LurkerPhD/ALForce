! GENERIC interface (function overloading)
module generic_mod
  implicit none

  ! Generic interface: swap can handle INTEGER, REAL, or arrays
  interface swap
    module procedure swap_int
    module procedure swap_real
  end interface

  interface max_value
    module procedure max_int
    module procedure max_real
  end interface

contains

  subroutine swap_int(a, b)
    integer, intent(inout) :: a, b
    integer :: tmp
    tmp = a
    a = b
    b = tmp
  end subroutine swap_int

  subroutine swap_real(a, b)
    real, intent(inout) :: a, b
    real :: tmp
    tmp = a
    a = b
    b = tmp
  end subroutine swap_real

  integer function max_int(a, b)
    integer, intent(in) :: a, b
    if (a > b) then
      max_int = a
    else
      max_int = b
    endif
  end function max_int

  real function max_real(a, b)
    real, intent(in) :: a, b
    if (a > b) then
      max_real = a
    else
      max_real = b
    endif
  end function max_real

end module generic_mod

program test_generic
  use generic_mod
  implicit none

  integer :: ia, ib
  real :: ra, rb

  ia = 10; ib = 20
  call swap(ia, ib)
  write(6, '(2i3)') ia, ib

  ra = 1.5; rb = 2.5
  call swap(ra, rb)
  write(6, '(2f4.1)') ra, rb

  write(6, '(i3)') max_value(7, 42)
  write(6, '(f4.1)') max_value(3.14, 2.71)
end program test_generic
