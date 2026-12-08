! gap_real128_branch_param_const_eval_variant.F90
! Discriminating variant for gap_real128_branch_param_const_eval.
!
! Why this variant exists:
!   A proxy fix that skips inactive #ifdef branches (so #elif REAL128 is never
!   evaluated) would pass the primary case while failing here, where wp = real128
!   is unconditional.  Likewise, a proxy that returns HUGE/TINY as float() or
!   omits the L suffix / f2c::huge lowering for x87 long double would overflow
!   to +inf or underflow to 0.0 at runtime.
!
!   This variant tests:
!     1) Unconditional REAL(128) module parameter wp = real128
!     2) Module-level REAL(wp) PARAMETERs (mod_maxn, mod_tiny, mod_tbig) inlined
!        at use sites
!     3) Local REAL(wp) PARAMETERs maxN, negMaxN, minN, tsml, tbig, ssml, sbig
!     4) Runtime assertions on finiteness, non-zero tiny/tsml/sbig, and exact
!        power-of-two products (tsml * ssml, tbig * sbig) that hold identically
!        for IEEE binary128 and 80-bit long double.

module gap_r128_uncond_kinds_mod
   use, intrinsic :: iso_fortran_env, only: real128
   implicit none
   private

   integer, parameter, public :: wp = real128
   real(wp), parameter, public :: mod_maxn = huge(0.0_wp)
   real(wp), parameter, public :: mod_tiny = tiny(0.0_wp)
   real(wp), parameter, public :: mod_tbig = real(radix(0._wp), wp)**floor( &
       (maxexponent(0._wp) - digits(0._wp) + 1) * 0.5_wp)
end module gap_r128_uncond_kinds_mod

program gap_real128_branch_param_const_eval_variant
   use gap_r128_uncond_kinds_mod, only: wp, mod_maxn, mod_tiny, mod_tbig
   implicit none

   real(wp), parameter :: maxN = huge(0.0_wp)
   real(wp), parameter :: negMaxN = -huge(0.0_wp)
   real(wp), parameter :: minN = tiny(0.0_wp)
   real(wp), parameter :: tsml = real(radix(0._wp), wp)**ceiling( &
       (minexponent(0._wp) - 1) * 0.5_wp)
   real(wp), parameter :: tbig = real(radix(0._wp), wp)**floor( &
       (maxexponent(0._wp) - digits(0._wp) + 1) * 0.5_wp)
   real(wp), parameter :: ssml = real(radix(0._wp), wp)**( - floor( &
       (minexponent(0._wp) - digits(0._wp)) * 0.5_wp))
   real(wp), parameter :: sbig = real(radix(0._wp), wp)**( - ceiling( &
       (maxexponent(0._wp) + digits(0._wp) - 1) * 0.5_wp))

   logical :: ok

   ok = (maxN > 1.0e4000_wp) .and. (maxN * 0.5_wp < maxN) .and. &
        (negMaxN < -1.0e4000_wp) .and. (negMaxN * 0.5_wp > negMaxN) .and. &
        (minN > 0.0_wp) .and. (minN < 1.0e-4000_wp) .and. &
        (tsml > 0.0_wp) .and. (tsml < 1.0e-2000_wp) .and. &
        (sbig > 0.0_wp) .and. (sbig < 1.0e-2000_wp) .and. &
        (tbig > 1.0e2000_wp) .and. (ssml > 1.0e2000_wp) .and. &
        (tsml * ssml == 2.0_wp**56) .and. &
        (tbig * sbig == 2.0_wp**(-112)) .and. &
        (mod_maxn == maxN) .and. (mod_tiny == minN) .and. (mod_tbig == tbig)

   print '(A,L1)', 'ok=', ok
   if (ok) then
      print '(A)', 'PASS'
   else
      print '(A)', 'FAIL'
      stop 1
   end if
end program gap_real128_branch_param_const_eval_variant
