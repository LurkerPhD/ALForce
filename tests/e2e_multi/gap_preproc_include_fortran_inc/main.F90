! gap_preproc_include_fortran_inc — Fortran 源通过 C 预处理器 #include 引入
! 一个包含 Fortran 代码的 .F90.inc 文件（MYSTRAN 的 BUILD_INFO_GENERATED /
! STATIC_LICENSES_GENERATED 模式：CMake 配置期生成 .F90.inc，.F90 源文件用
! #include 展开）。
!
! gfortran 对 .F90（大写扩展名）自动启用 cpp 预处理，展开 #include 后编译
! 运行正常；deepf2c 转换时把文件级（PROGRAM 之后）的顶层 #include 逐字透传
! 进生成的 C++，并把它降级为一个隐式 MAIN__ 单元，导致：
!   1) PROGRAM 的 MAIN__ 与隐式 MAIN__ 重定义；
!   2) g++ 把 Fortran .inc 当 C++ 编译（subroutine / 引号字符串等语法错误）。
program gap_preproc_include_fortran_inc
  call print_inc_msg()
  print *, 'main reached'
end program gap_preproc_include_fortran_inc

#include "main_inc.F90.inc"
