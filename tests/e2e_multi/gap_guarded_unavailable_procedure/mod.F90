! From prima consts.F90 and huge.F90. Only a compatible build exports wp when requested.
#ifndef HAVE_KIND
#define HAVE_KIND 0
#endif
module kinds
#if HAVE_KIND == 1
  integer, parameter :: wp = -2
#endif
end module
