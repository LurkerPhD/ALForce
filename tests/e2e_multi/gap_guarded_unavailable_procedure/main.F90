! Reduced from prima/fortran/common/huge.F90.
#ifndef HAVE_KIND
#define HAVE_KIND 0
#endif
module limits
  implicit none
contains
#if HAVE_KIND == 1
  pure elemental function unavailable(x) result(y)
    use kinds, only: wp
    implicit none
    real(wp), intent(in) :: x
    real(wp) :: y
    y = x + x
  end function
#else
  integer function twice(x)
    integer, intent(in) :: x
    twice = x+x
  end function
#endif
end module
program main
  use limits
  implicit none
#if HAVE_KIND == 1
  print *,0
#else
  if (twice(2) /= 4) stop 1
  print *,twice(2)
#endif
end program
