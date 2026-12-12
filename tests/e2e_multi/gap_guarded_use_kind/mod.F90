! From prima consts.F90 and huge.F90. Only a compatible build exports wp when requested.
#ifndef HAVE_KIND
#define HAVE_KIND 1
#endif
module kinds
#if HAVE_KIND == 1
  use iso_fortran_env, only: wp => real64
#endif
  implicit none
end module
