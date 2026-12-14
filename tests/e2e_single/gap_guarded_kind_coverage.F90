! Reduced from prima/fortran/common/consts.F90. The precision choice and
! the compiler-specific tolerance must cover independent macro domains.
#if !defined PRIMA_PPF_H
#define PRIMA_PPF_H
#if !defined PRIMA_REAL_PRECISION
#define PRIMA_REAL_PRECISION 64
#endif
#if !defined PRIMA_HP_AVAILABLE
#if (defined __NAG_COMPILER_BUILD && __NAG_COMPILER_BUILD > 7200)
#define PRIMA_HP_AVAILABLE 1
#else
#define PRIMA_HP_AVAILABLE 0
#endif
#endif
#if PRIMA_HP_AVAILABLE != 1 && PRIMA_REAL_PRECISION < 32
#undef PRIMA_REAL_PRECISION
#define PRIMA_REAL_PRECISION 32
#endif
#if !defined PRIMA_QP_AVAILABLE
#if defined __GFORTRAN__ || defined __INTEL_COMPILER || defined __NAG_COMPILER_BUILD
#define PRIMA_QP_AVAILABLE 1
#else
#define PRIMA_QP_AVAILABLE 0
#endif
#endif
#if PRIMA_QP_AVAILABLE != 1 && PRIMA_REAL_PRECISION > 64
#undef PRIMA_REAL_PRECISION
#define PRIMA_REAL_PRECISION 64
#endif
#endif
module consts_mod
use, intrinsic :: iso_fortran_env, only : SP => REAL32, DP => REAL64
#if PRIMA_HP_AVAILABLE == 1
use, intrinsic :: iso_fortran_env, only : HP => REAL16
#endif
#if PRIMA_QP_AVAILABLE == 1
use, intrinsic :: iso_fortran_env, only : QP => REAL128
#endif
implicit none
integer, parameter :: RP_DFT = kind(0.0)
! Define the real kind to be used in the Fortran code.
#if PRIMA_REAL_PRECISION == 0
integer, parameter :: RP = RP_DFT
#elif (PRIMA_REAL_PRECISION == 16 && PRIMA_HP_AVAILABLE == 1)
integer, parameter :: RP = HP
#elif PRIMA_REAL_PRECISION == 32
integer, parameter :: RP = SP
#elif PRIMA_REAL_PRECISION == 64
integer, parameter :: RP = DP
#elif (PRIMA_REAL_PRECISION == 128 && PRIMA_QP_AVAILABLE == 1)
integer, parameter :: RP = QP
#else
integer, parameter :: RP = DP  ! Double precision
#endif
real(rp), parameter :: half = 0.5_rp
#if (defined FLANG && MAJOR <= 19) || (defined NAG && BUILD <= 7200) || (defined INTEL && VERSION < 16)
  real(rp), parameter :: tol = half
#else
  real(rp), parameter :: tol = half + half
#endif
end module

program check_tol
  use consts_mod, only: tol
  implicit none
  if (tol /= 1.0d0) stop 1
  print '(F4.1)', tol
end program
