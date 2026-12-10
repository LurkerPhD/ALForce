! gap_kind_branch_extent_overflow.F90
!   来源: benchmark/026-bspline-fortran/bspline-fortran/src/bspline_sub_module.f90
!         (stem bspline_sub_module, 子目录 src; db4ink_default 的
!          `allocate(temp(nx*ny*nz*nq))`)
!   生产失败: CRASHED — 全部 9 个 bspline 测试 abort "double free or corruption"
!
! 形状 (生产里逐字节对应):
!   * 一个 KIND 参数在条件编译的多个分支里各声明一次 (bspline_kinds_module
!     的 `ip`), 构建实际编译的那一支才是它的值;
!   * 使用者用 `integer(ip)` 声明尺寸变量, 并以这些变量组成乘积作为
!     ALLOCATE 的 extent。
!
! 缺陷 (实测, 只读探针, 未改 src/):
!   生成的 C++ 把乘积 **每一个中间结果都折叠成 f2c_i1** (int8), 与构建实际
!   编译的分支无关 —— 在未定义任何宏的构建里参考编译器走 `#else` (ip=int32),
!   C++ 仍然发出
!         static_cast<f2c_i1>(static_cast<f2c_i1>(nx * ny) * nz) * nq
!   6*6*6*6 = 1296 -> int8 截断 -> -240。生产里这个值直接成为 allocatable
!   数组的 extent, 于是堆被踩坏, 后续 deallocate 报 double free。
!
!   注意: 同一单元的 **声明** 是按分支正确发出的 (`#else` 臂里是
!   `static f2c_i4 nx`), 只有 **表达式结果的 kind** 走成了折叠值 —— 即
!   `ip` 被解到源码顺序第一条声明 (`int8`, 1 字节, 见 `#ifdef INT8` 支),
!   而该值被当成表达式宽度用到了每一个分支里。判据是构建实际编译了哪一支,
!   不是源码顺序的第一支。
!
! Fortran:   通过 (编译并运行, 打印 ntot=1296 / PASS)
! alforce:   DIFF (打印 ntot=-240 / FAIL)

program gap_kind_branch_extent_overflow
  use, intrinsic :: iso_fortran_env, only: int8, int16, int32, int64
  implicit none

  ! 同一个名字在每个条件编译分支里各声明一次 —— 取哪一条必须由构建实际
  ! 编译的那一支决定 (与 bspline_kinds_module 的 `ip` 完全同形)。
#ifdef INT8
  integer, parameter :: ip = int8
#elif INT16
  integer, parameter :: ip = int16
#elif INT32
  integer, parameter :: ip = int32
#elif INT64
  integer, parameter :: ip = int64
#else
  integer, parameter :: ip = int32
#endif

  integer(ip), parameter :: nx = 6, ny = 6, nz = 6, nq = 6
  integer(ip) :: ntot
  real, allocatable :: temp(:)

  ! 与 db4ink_default 的 `allocate(temp(nx*ny*nz*nq))` 同形: 乘积的宽度
  ! 由 integer(ip) 决定, 不能由某个被丢弃分支的宽度决定。
  ntot = nx*ny*nz*nq
  print '(A,I0)', 'ntot=', ntot

  if (ntot == 1296) then
    allocate(temp(ntot))
    temp = 1.0
    print '(A,I0)', 'size=', size(temp)
    print '(A)', 'PASS'
    deallocate(temp)
  else
    print '(A)', 'FAIL'
    stop 1
  end if
end program gap_kind_branch_extent_overflow
