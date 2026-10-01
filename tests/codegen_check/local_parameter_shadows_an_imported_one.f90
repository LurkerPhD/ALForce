! CODEGEN_CHECK
! 反向红线: 内层 PARAMETER 必须**遮蔽**同名的 USE 导入(Fortran 作用域规则)。
!
! 模块给 real32, 本程序单元给 real64 —— Fortran 取内层, 所以 x 应为 8 字节。
! 这条与前一条同源但方向相反: 前一条是"本地声明必须被看见", 这条是
! "看见的是本地的那个, 不是外层的"。只测前一条的话, 一个"总是取最外层"的
! 实现也能过。
!
! 两个单元放同一个源文件: 断言是文件级的, 合并后模块与程序仍在同一份生成物内。
! CHECK: HAS f2c_r8
! CHECK: NOT f2c_r4
module m
  use iso_fortran_env, only: real32
  integer, parameter :: wp = real32
end module m
program p
  use m, only: wp
  use iso_fortran_env, only: real64
  implicit none
  integer, parameter :: wp = real64
  real(kind=wp) :: x
  x = 1.0_wp
  print *, x
end program
