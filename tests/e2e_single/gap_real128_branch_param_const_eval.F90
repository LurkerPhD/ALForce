! gap_real128_branch_param_const_eval.F90
! Extracted from:
!   benchmark/026-bspline-fortran/bspline-fortran/src/bspline_kinds_module.F90
!   benchmark/026-bspline-fortran/bspline-fortran/src/bspline_blas_module.F90 (dnrm2)
! Failure mode: F2C_FAIL (transpile aborts with E_UNSUP [R2] PARAMETER initializer
!   is not constant across its guard for maxn, tbig, ssml)
! Root cause:
!   wp is selected by #ifdef REAL32 / #elif REAL64 / #elif REAL128 / #else.
!   Under the #elif REAL128 guard branch (f2c_r16: maxexponent=16384,
!   minexponent=-16381, digits=113):
!     1) _real_model in src/alforce/kind_defaults.py omits HUGE/TINY for
!        maxexponent > 1024, so huge(0.0_wp) has no constant value on that arm.
!     2) apply_binary_const in src/alforce/passes/_const_helpers.py evaluates
!        2.0 ** 8136 (tbig) and 2.0 ** 8247 (ssml) in Python 64-bit float,
!        raising OverflowError -> None on that arm.
! Fortran:   PASS (all 4 suite configs: gfortran/ifort x i4/i8, empty stderr)
! alforce:   FAIL (E_UNSUP [R2] on maxn, tbig, ssml; no .cpp generated)

module gap_r128_param_kinds_mod
   use, intrinsic :: iso_fortran_env, only: real32, real64, real128
   implicit none
   private

#ifdef REAL32
   integer, parameter, public :: wp = real32
#elif REAL64
   integer, parameter, public :: wp = real64
#elif REAL128
   integer, parameter, public :: wp = real128
#else
   integer, parameter, public :: wp = real64
#endif
end module gap_r128_param_kinds_mod

program gap_real128_branch_param_const_eval
   use gap_r128_param_kinds_mod, only: wp
   implicit none

   real(wp), parameter :: maxN = huge(0.0_wp)
   real(wp), parameter :: tsml = real(radix(0._wp), wp)**ceiling( &
       (minexponent(0._wp) - 1) * 0.5_wp)
   real(wp), parameter :: tbig = real(radix(0._wp), wp)**floor( &
       (maxexponent(0._wp) - digits(0._wp) + 1) * 0.5_wp)
   real(wp), parameter :: ssml = real(radix(0._wp), wp)**( - floor( &
       (minexponent(0._wp) - digits(0._wp)) * 0.5_wp))
   real(wp), parameter :: sbig = real(radix(0._wp), wp)**( - ceiling( &
       (maxexponent(0._wp) + digits(0._wp) - 1) * 0.5_wp))

   logical :: ok

   ! Under the active #else branch (wp = real64: radix=2, minexponent=-1021,
   ! maxexponent=1024, digits=53):
   !   tsml = 2**(-511), tbig = 2**486, ssml = 2**537, sbig = 2**(-538)
   ! All four are exact IEEE-754 binary64 normal numbers (no denormals).
   ok = (maxN > 1.0e300_wp) .and. &
        (tsml == 2.0_wp**(-511)) .and. &
        (tbig == 2.0_wp**486) .and. &
        (ssml == 2.0_wp**537) .and. &
        (sbig == 2.0_wp**(-538))

   print '(A,L1)', 'ok=', ok
   if (ok) then
      print '(A)', 'PASS'
   else
      print '(A)', 'FAIL'
      stop 1
   end if
end program gap_real128_branch_param_const_eval
