! 反向红线(不许过度加宽): wp=>sp 取自同一个 LA_CONSTANTS(4), 必须仍是单精度。
! 修复若靠"看到 wp 就 8 字节"过测试, 这条会红。
subroutine USESINGLE(A4, B4, C4)
  use LA_CONSTANTS, only: wp=>sp, zero=>szero
  real(wp) :: A4, B4, C4, T
  T = zero
  C4 = A4 + B4 + T
end subroutine USESINGLE
