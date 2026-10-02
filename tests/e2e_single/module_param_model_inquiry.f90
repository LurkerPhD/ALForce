! 模块 PARAMETER 里用模型查询内建 (RADIX/MINEXPONENT/MAXEXPONENT) 算出的值,
! 必须与 gfortran 逐位相同 —— 它们是 SAFMIN/SAFMAX 这类常数的唯一来源。
module LA_CONSTANTS
  implicit none
  integer, parameter :: sp = kind(1.e0)
  real(sp), parameter :: sone = 1.0_sp
  real(sp), parameter :: ssafmin = real(radix(0._sp),sp)**max( &
     minexponent(0._sp)-1, &
     1-maxexponent(0._sp) &
  )
  real(sp), parameter :: ssafmax = sone / ssafmin
end module LA_CONSTANTS

program p
  use LA_CONSTANTS, only: one=>sone, safmin=>ssafmin, safmax=>ssafmax
  implicit none
  print '(A,ES24.17)', 'one    ', one
  print '(A,ES24.17)', 'safmin ', safmin
  print '(A,ES24.17)', 'safmax ', safmax
end program p
