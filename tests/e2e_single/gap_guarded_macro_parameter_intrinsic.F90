! Reduced from PRIMA fortran/common/consts.F90 (MHM -> MAXHISTMEM).
! The macro may be supplied by the build. The constant must keep that choice
! through MIN; the default is clipped to 100, an override of 7 is not.
#if !defined GAP_INTRINSIC_HISTORY_MB
#define GAP_INTRINSIC_HISTORY_MB 300
#endif
program gap_guarded_macro_parameter_intrinsic
  implicit none
  integer, parameter :: mhm = GAP_INTRINSIC_HISTORY_MB
  integer, parameter :: maxhistmem = min(mhm, 100)
  print '(I0)', maxhistmem
end program gap_guarded_macro_parameter_intrinsic
