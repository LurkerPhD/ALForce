! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / array_function_1.f90
! Red: CRASH -- cluster crash
! Root cause (triage): killed by signal 6: terminate called after throwing
! an instance of 'std::length_error'
! ------------------------------------------------------------------------

! { dg-do run }
! PR fortran/30720
program array_function_1
  integer :: a(5), b, l, u
  l = 4
  u = 2

  a = (/ 1, 2, 3, 4, 5 /)

  b = f(a(l:u) - 2)
  if (b /= 0) STOP 1

  b = f(a(4:2) - 2)
  if (b /= 0) STOP 2

  b = f(a(u:l) - 2)
  if (b /= 3) STOP 3

  b = f(a(2:4) - 2)
  if (b /= 3) STOP 4

  contains
    integer function f(x)
      integer, dimension(:), intent(in) :: x
      f = sum(x)
    end function
end program
