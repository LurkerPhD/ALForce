! gap_preproc_include_fortran_inc_2 — Fortran 源通过 C 预处理器 #include 引入
! 一个包含 Fortran 代码的 .inc 文件（MYSTRAN 的 BUILD_INFO_GENERATED /
! STATIC_LICENSES_GENERATED 模式：CMake 配置期生成 .F90.inc，.F90 源文件用
! #include 展开）。
!
! 与 gap_preproc_include_fortran_inc 的 PROGRAM 变体不同，本单元是
! SUBROUTINE-only：subroutine 之后的文件级 #include 使用尖括号形式
! （#include <GEN.inc>）。尖括号形式不搜索源文件所在目录，且 .inc 不在
! pipeline 的 --include-dir 中，因此 step2_preproc 无法解析该 include，
! 将其逐字透传进生成的 C++ 并降级为一个隐式 MAIN__ 单元。g++ 随后把
! Fortran 语法的 .inc 当 C++ 编译，在 WRITE(IUNIT,'(A)') '' 处报
! "empty character constant" —— 与 MYSTRAN PRINT_BUILD_INFO 的 BUILD_FAIL
! 完全一致（构建日志 014.log）。
SUBROUTINE PRINT_BUILD_INFO (PRINT_LICENSES)
   IMPLICIT NONE
   LOGICAL, INTENT(IN) :: PRINT_LICENSES

   IF (.NOT. PRINT_LICENSES) THEN
      WRITE(*,'(A)') 'build ok'
   ELSE
      WRITE(*,'(A)') 'licenses'
   END IF

END SUBROUTINE PRINT_BUILD_INFO

#include <GEN.inc>
