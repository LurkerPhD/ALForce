! gap_guarded_use_fallback_param.F90
!
! Origin: benchmark/029-netcdf-fortran/netcdf-fortran/fortran/module_netcdf_nc_data.F90 (lines 47-76)
!         EDD stem: pres_temp_4D_rd (examples/F77/pres_temp_4D_rd.F, examples/F90/pres_temp_4D_rd.F90)
!         Whole-program transpile fails to seal BoundProgram (0 entities, no output from pipeline
!         for all 80 parsed files including pres_temp_4D_rd).
!
! Pattern:
!   A module conditionally imports intrinsic kind parameters from iso_fortran_env
!   under `#ifdef HAVE_F2008`, defines matching private fallback PARAMETERs via
!   selected_real_kind / selected_int_kind under `#ifndef HAVE_F2008`, and then
!   defines unguarded PARAMETER aliases (`rk4 = real32`, `ik4 = int32`).
!   Nothing defines HAVE_F2008, so the fallback arm is the only live one, yet
!   alforce rejects `rk4`/`ik4` with:
!     error[E_UNSUP]: [R2] PARAMETER 'rk4' initializer is not constant across its guard
!     error[E_UNBOUND]: kind selector for 'x' is not covered/constant across guard
!     error[E_STORAGE_LAYOUT]: ... has unresolved size/alignment or uncovered layout domain
!
! Fortran: PASS (compiles & runs cleanly on gfortran/ifort x i4/i8, empty stderr)
! alforce: FAIL (E_UNSUP / E_UNBOUND / E_STORAGE_LAYOUT; no .cpp produced)

module gap_guarded_use_fallback_param_mod
#ifdef HAVE_F2008
  use iso_fortran_env, only: real32, int32
#endif
  implicit none
#ifndef HAVE_F2008
  integer, parameter, private :: real32 = selected_real_kind(p=6, r=37)
  integer, parameter, private :: int32  = selected_int_kind(9)
#endif
  integer, parameter :: rk4 = real32
  integer, parameter :: ik4 = int32
end module gap_guarded_use_fallback_param_mod

program gap_guarded_use_fallback_param
  use gap_guarded_use_fallback_param_mod, only: rk4, ik4
  implicit none
  real(rk4) :: x
  integer(ik4) :: n
  if (rk4 /= selected_real_kind(p=6, r=37)) stop 1
  if (ik4 /= selected_int_kind(9)) stop 2
  x = 1.5_rk4
  n = 42_ik4
  if (x /= 1.5_rk4) stop 3
  if (n /= 42_ik4) stop 4
  print '(A,I0,A,I0)', 'PASS rk4=', rk4, ' ik4=', ik4
end program gap_guarded_use_fallback_param
