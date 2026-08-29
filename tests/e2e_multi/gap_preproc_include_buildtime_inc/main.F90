! gap_preproc_include_buildtime_inc — Fortran 源通过 C 预处理 #include 引入一个
! 由构建系统在配置期生成的 .F90.inc 文件（MYSTRAN 的
! STATIC_LICENSES_GENERATED / BUILD_INFO_GENERATED 模式：CMake configure 阶段把
! AUTO-GENERATED 的 Fortran 代码写到 Source/INCLUDE/，.F90 源文件末尾用
! 尖括号 #include <name> 展开，构建时通过 include_directories(Source/INCLUDE)
! 暴露给编译器）。
!
! 与 gap_preproc_include_fortran_inc_3（.inc 已存在于测试目录且通过
! --include-dir 暴露给 pipeline → 预处理期内联展开 → 转换成功）不同：
! 本案例的 .inc 位于 geninc/ 子目录，deepf2c pipeline 的 --include-dir
! （tests、tests/e2e_single、tests/include）与源文件目录均不含它 —— 等价于
! MYSTRAN 场景里 .inc 在转换时刻尚未生成（CMake configure 晚于 deepf2c
! 转换），因此 #include 无法在预处理期解析，被逐字透传进生成的 C++ 并
! 降级为一个隐式 MAIN__ 单元；g++ 随后把 Fortran 语法的 .inc 当 C++ 编译，
! 在 WRITE(IUNIT,'(A)') '' 处报 "empty character constant" —— 与 MYSTRAN
! PRINT_BUILD_INFO 的 BUILD_FAIL 完全一致（构建日志 026.log）。
!
! Source: benchmarks/MYSTRAN/Source/MAIN/PRINT_BUILD_INFO.F90
! Prod cycle: MAIN/PRINT_BUILD_INFO  Failure: BUILD_FAIL
SUBROUTINE PRINT_BUILD_INFO (PRINT_LICENSES)
   IMPLICIT NONE
   LOGICAL, INTENT(IN) :: PRINT_LICENSES

   IF (.NOT. PRINT_LICENSES) THEN
      WRITE(*,'(A)') 'build ok'
   ELSE
      CALL PRINT_LICENSE(6)
   END IF

END SUBROUTINE PRINT_BUILD_INFO

#include <GEN.F90.inc>
