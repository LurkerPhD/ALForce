! Minimal reproducer from build_openfast (WaveTank transitive root blocker
! modules/nwtc-library/src/ModVar.f90):
!   ModVar::rvec_to_tan_inv (line 1361) calls GNU/Intel intrinsic COTAN(x):
!     a = (1.0_R8Ki - 0.5_R8Ki * theta * cotan(0.5_R8Ki * theta)) / theta**2
! Fails transpilation with:
!   error[E_UNBOUND]: function 'cotan' has no known result type
module m_cotan_check
  implicit none
  real(8), parameter :: C_CONST = cotan(1.0_8)
contains
  pure function tan_inv_coeff(theta) result(a)
    real(8), intent(in) :: theta
    real(8) :: a
    a = (1.0_8 - 0.5_8 * theta * cotan(0.5_8 * theta)) / (theta**2)
  end function tan_inv_coeff
end module m_cotan_check

program gap_cotan_intrinsic
  use m_cotan_check
  implicit none
  real(4) :: x4, y4
  real(8) :: x8, y8, a_coeff
  real(8) :: arr(3), out_arr(3)

  x4 = 0.75_4
  y4 = cotan(x4)
  x8 = 0.75_8
  y8 = cotan(x8)
  a_coeff = tan_inv_coeff(1.2_8)
  arr = [0.5_8, 1.0_8, -0.75_8]
  out_arr = cotan(arr)

  print '(A,F12.5)', 'r4=', y4
  print '(A,F16.12)', 'r8=', y8
  print '(A,F16.12)', 'const=', C_CONST
  print '(A,F16.12)', 'coeff=', a_coeff
  print '(A,3(1X,F16.12))', 'arr=', out_arr
end program gap_cotan_intrinsic
