#if !defined P_PREC
#define P_PREC 64
#endif
module m_mem
  use, intrinsic :: iso_fortran_env, only : SP => REAL32, DP => REAL64
  implicit none
#if P_PREC == 32
  integer, parameter :: RP = SP
#else
  integer, parameter :: RP = DP
#endif
  interface alloc_v
    module procedure alloc_sp, alloc_dp
  end interface
contains
  subroutine alloc_sp(x, n)
    real(SP), allocatable, intent(out) :: x(:)
    integer, intent(in) :: n
    allocate(x(n))
    x = 32.0_SP
  end subroutine alloc_sp
  subroutine alloc_dp(x, n)
    real(DP), allocatable, intent(out) :: x(:)
    integer, intent(in) :: n
    allocate(x(n))
    x = 64.0_DP
  end subroutine alloc_dp
end module m_mem
program p
  use m_mem, only : RP, alloc_v
  implicit none
  real(RP), allocatable :: v(:)
  call alloc_v(v, 2)
  if (abs(v(1) - 64.0_RP) > 1.0e-6_RP) stop 1
  print '(2F7.1)', v(1), v(2)
end program p
