! PRIVATE / PUBLIC access control
module access_mod
  implicit none
  private                    ! default is private
  public :: add, get_counter ! explicitly public
  public :: public_const     ! public constant

  real, parameter :: public_const = 2.71828  ! Euler's number approximation
  integer, private :: counter = 0            ! private module variable

contains

  real function add(a, b)
    real, intent(in) :: a, b
    counter = counter + 1    ! access private variable
    add = a + b
  end function add

  integer function get_counter()
    get_counter = counter
  end function get_counter

  ! This function is private (not in PUBLIC list)
  real function subtract(a, b)
    real, intent(in) :: a, b
    subtract = a - b
  end function subtract

end module access_mod

program test_access
  use access_mod
  implicit none

  write(6, '(f6.3)') add(1.0, 2.0)
  write(6, '(f6.3)') add(3.0, 4.0)
  write(6, '(i3)') get_counter()
  write(6, '(f8.5)') public_const

  ! NOTE: subtract() and counter are private - cannot be called here
end program test_access
