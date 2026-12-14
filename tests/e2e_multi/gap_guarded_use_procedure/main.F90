! Reduced from prima/fortran/common/huge.F90.
#ifndef HAVE_KIND
#define HAVE_KIND 1
#endif
module limits
  implicit none
contains
#if HAVE_KIND == 1
  pure elemental function twice(x) result(y)
    use kinds, only: wp
    implicit none
    real(wp), intent(in) :: x
    real(wp) :: y
    y = x + x
  end function
#endif
end module
program main
  use limits
  implicit none
#if HAVE_KIND == 1
  real(8) :: result
  result = twice(0.5d0)
  if (result /= 1.0d0) stop 1
  print '(F4.1)', result
#else
  print *,0
#endif
end program
