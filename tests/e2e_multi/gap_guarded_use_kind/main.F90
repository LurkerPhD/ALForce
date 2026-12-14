#ifndef HAVE_KIND
#define HAVE_KIND 1
#endif
program main
#if HAVE_KIND == 1
  use kinds, only: wp
  implicit none
  real(wp), parameter :: x=0.5_wp
  if (kind(x) /= 8) stop 1
  print '(F4.1)',x
#else
  print *,0
#endif
end program
