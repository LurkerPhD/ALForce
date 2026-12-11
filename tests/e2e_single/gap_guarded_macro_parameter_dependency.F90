! PRIMA c/bobyqa_c.f90 imports RP and IK from fortran/common/consts.F90.
! That module fails to convert even on its own: E_UNSUP says the
! MAXHISTMEM PARAMETER initializer is not constant across its guard.
! Reduce consts.F90's MHM -> MAXHISTMEM dependency and ppf.h's default
! PRIMA_MAX_HIST_MEM_MB macro. Neither MIN nor HUGE is needed to trigger it.

#if !defined GAP_HISTORY_MB
#define GAP_HISTORY_MB 300
#endif

program check_history_limit
  implicit none
  integer, parameter :: mhm = GAP_HISTORY_MB
  integer, parameter :: maxhistmem = mhm

  if (maxhistmem /= 300) stop 1
  print '(A,I0)', 'PASS: maxhistmem=', maxhistmem
end program check_history_limit
