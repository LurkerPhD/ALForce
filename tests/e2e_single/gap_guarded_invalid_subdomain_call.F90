#if !defined P_PREC
#define P_PREC 64
#endif
#if !defined P_HP
#define P_HP 0
#endif

module m_consts
  use, intrinsic :: iso_fortran_env, only : SP => REAL32, DP => REAL64
#if P_HP == 1
  use, intrinsic :: iso_fortran_env, only : HP => REAL16
#endif
  implicit none
#if P_PREC == 16 && P_HP == 1
  integer, parameter :: RP = HP
#elif P_PREC == 32
  integer, parameter :: RP = SP
#elif P_PREC == 64
  integer, parameter :: RP = DP
#else
  integer, parameter :: RP = DP
#endif
end module m_consts

module m_eval
  use m_consts, only : RP
  implicit none
contains
  function foo(x) result(y)
    real(RP), intent(in) :: x
    real(RP) :: y
    y = max(x, x * x)
  end function foo
end module m_eval

program p
  use m_consts, only : RP
  use m_eval, only : foo
  implicit none
  real(RP) :: a, b
  a = 2.0_RP
  b = foo(a)
  print *, b
end program p
