#if !defined P_PREC
#define P_PREC 64
#endif
module m_gk
  use, intrinsic :: iso_fortran_env, only : SP => REAL32, DP => REAL64
  implicit none
#if P_PREC == 32
  integer, parameter :: RP = SP
#elif P_PREC == 64
  integer, parameter :: RP = DP
#else
  integer, parameter :: RP = DP
#endif
contains
  function to_real_sum(a, b) result(r)
    integer, intent(in) :: a, b
    real(RP) :: r
    r = add_r(real(a, RP), real(b, RP))
  end function to_real_sum
  function add_r(x, y) result(z)
    real(RP), intent(in) :: x, y
    real(RP) :: z
    z = x + y
  end function add_r
end module m_gk
program gap_guarded_real_kind_cast
  use m_gk, only : RP, to_real_sum
  implicit none
  real(RP) :: v
  v = to_real_sum(1, 3)
  if (abs(v - 4.0_RP) > 1.0e-6_RP) stop 1
  print '(F6.2)', v
end program gap_guarded_real_kind_cast
