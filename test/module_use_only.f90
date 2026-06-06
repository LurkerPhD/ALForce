! USE with ONLY clause
module my_lib
  implicit none
  integer, parameter :: a = 1, b = 2, c = 3
  real, parameter :: x = 1.0, y = 2.0, z = 3.0
contains
  subroutine show_all()
    write(6, '(3i2)') a, b, c
  end subroutine show_all
end module my_lib

! Only import a, c and show_all
program test_use_only
  use my_lib, only: a, c, show_all
  write(6, '(2i2)') a, c
  call show_all()
end program test_use_only
