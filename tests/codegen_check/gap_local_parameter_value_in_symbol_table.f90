! CODEGEN_CHECK
! 局部 PARAMETER 的值必须进入全局符号表 —— 否则 kind selector 折不掉。
!
! 语料: benchmarks/lapack/TESTING/EIG/schkdmd.f90 (及其 c/d/z 兄弟):
!
!       use iso_fortran_env
!       integer, parameter :: WP = real32
!       tol = 10.0 * real(m, wp) * eps
!
! 转换后曾发出:
!
!       tol = 10.0f * f2c::real(m, wp) * eps;      <- 'wp' 未声明, 且 kind 没折叠
!
! 两件事同时错, 同一个根: wp 在发射的单元里**没有声明**, 且 kind selector 没有
! 折叠, 于是 real(m, wp) 保留两个实参。值不是在 PARSER 丢的(声明带
! initial_value, 发射器读 HIR 声明所以能正确写出初始化式), 是在**符号表**丢的:
! symbol_collector._collect_regular_decl 建了符号并同步了类型/数组性/维度/属性,
! 却没同步 init_value。于是 eval_kind_constant 走 init_value 返回 None。
!
! USE 导入那条路(module_use_pass)把值带进了表, 所以导入的常量能解析、
! 局部的不能 —— 两条路不一致, 这才算缺陷而不是设计。
!
! 本文件用 real32 而不是字面量, 就是为了让 selector 必须走符号表。
! CHECK: NOT f2c::real(m, wp)
! CHECK: HAS static_cast<f2c_r4>(m)
program p
  use iso_fortran_env
  integer, parameter :: wp = real32
  real :: m
  m = 1.0
  print *, real(m, wp)
end program
