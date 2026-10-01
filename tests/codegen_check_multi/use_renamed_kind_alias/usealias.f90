! 使用方: 用 ONLY 把 dp 重命名成 wp, 把 dzero 重命名成 zero。
! 推理与语料事实见 la_constants.f90。
subroutine S(A, B, C)
  use LA_CONSTANTS, only: wp=>dp, zero=>dzero
  real(wp) :: A, B, C, T
  T = zero
  C = A + B + T
end subroutine S
