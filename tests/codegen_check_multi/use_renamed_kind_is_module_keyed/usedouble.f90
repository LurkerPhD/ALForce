! 双精度使用方: wp=>dp 取自 LA_CONSTANTS(8), 必须是 8 字节。
! 哑元叫 A8/B8/C8 是为了让 CHECK 的 pattern 在混合文本里唯一(见 la_constants.f90)。
subroutine USEDOUBLE(A8, B8, C8)
  use LA_CONSTANTS, only: wp=>dp, zero=>dzero
  real(wp) :: A8, B8, C8, T
  T = zero
  C8 = A8 + B8 + T
end subroutine USEDOUBLE
