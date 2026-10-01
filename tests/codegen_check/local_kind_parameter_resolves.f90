! CODEGEN_CHECK
! 本单元自己的 kind PARAMETER 必须能被解析 —— 作用域内层优先。
!
! 语料事实(ddmd/zdmd 的 free(): invalid pointer), benchmarks/lapack/TESTING/EIG/dchkdmd.f90:
!
!       PROGRAM DMD_TEST
!       use iso_fortran_env, only: real64
!       IMPLICIT NONE
!       integer, parameter :: WP = real64
!       REAL(KIND=WP), ALLOCATABLE, DIMENSION(:) :: DA, DL, DR
!
! eval_kind_constant **只查 global 作用域**(gs.lookup_global(name)), 而一个程序
! 单元自己声明的 PARAMETER 在**当前单元**作用域里 —— 于是 WP 查不到,
! DA/DL/DR 停在 f2c_r4(正确是 f2c_r8)。
!
! 后果是**堆越界写**: DLATM1 按 DOUBLE PRECISION 往 4 字节分配里写 8 字节。
! valgrind 实测 "Invalid write of size 8 at dlatm1_ -> dlatmr_ -> MAIN__",
! 地址 "0 bytes after a block of size 40 alloc'd at f2c::arr<float,1>::resize(int)"。
! 损坏在之后任意一次 free() 才暴露 —— 表现为 dtrevc3_ 里的
! free(): invalid pointer, 即 ddmd/zdmd 两个 ctest 用例(×2 变体)失败。
!
! 为什么必须用 `use iso_fortran_env, only: real64`: 这样 WP 的值是
! HirVariable('real64'), 走 intrinsic_module_kind 那条既有通路, 把本缺陷与
! "KIND() 不折叠"分开钉住。
!
! 这个 pattern 很粗(f2c_r4 一处都不许有) —— 夹具就是为它设计的: 全程序只声明
! 一个 real 数组, 宽度一旦停错就必然出现 f2c_r4。
! CHECK: HAS f2c_r8
! CHECK: NOT f2c_r4
program p
  use iso_fortran_env, only: real64
  implicit none
  integer, parameter :: wp = real64
  real(kind=wp), allocatable, dimension(:) :: da
  allocate(da(3))
  da(1) = 1.0_wp
  print *, da(1)
end program
