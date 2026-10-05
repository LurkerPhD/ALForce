! gap_preproc_include_fortran_inc_3 — Fortran 源通过 C 预处理 #include 引入一个
! 位于单独 INCLUDE 子目录（inc/）的 .F90.inc 文件（MYSTRAN 的
! STATIC_LICENSES_GENERATED / BUILD_INFO_GENERATED 模式：.inc 由 CMake 配置期
! 生成到 Source/INCLUDE/，.F90 源文件用 #include <name> 展开，构建时通过
! include_directories(Source/INCLUDE) 暴露给编译器）。
!
! 与 gap_preproc_include_fortran_inc（同目录双引号）和
! gap_preproc_include_fortran_inc_2（同目录尖括号，step2_preproc 修复后在
! 预处理期解析展开）不同：本案例的 .inc 位于源文件所在目录之外的 INCLUDE
! 子目录，alforce pipeline 的 --include-dir（tests、tests/e2e_single、
! tests/include）与源文件目录均不含它，因此 #include 无法在预处理期解析，
! 被逐字透传进生成的 C++ 并降级为一个隐式 MAIN__ 单元；g++ 随后把 Fortran
! 语法的 .inc 当 C++ 编译，在 WRITE(IUNIT,'(A)') '' 处报
! "empty character constant" —— 与 MYSTRAN PRINT_BUILD_INFO 的 BUILD_FAIL
! 完全一致（构建日志 011.log）。
SUBROUTINE PRINT_BUILD_INFO (PRINT_LICENSES)
   IMPLICIT NONE
   LOGICAL, INTENT(IN) :: PRINT_LICENSES

   IF (.NOT. PRINT_LICENSES) THEN
      WRITE(*,'(A)') 'build ok'
   ELSE
      WRITE(*,'(A)') 'licenses'
   END IF

END SUBROUTINE PRINT_BUILD_INFO

#include <GEN.F90.inc>
