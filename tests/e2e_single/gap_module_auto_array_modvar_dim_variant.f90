! gap_module_auto_array_modvar_dim_variant — 判别变体：CONTAINS 子程序的
! dummy 数组维度引用模块级 SAVE 变量时同样需要 F2C_ABI_MODULE 前缀。
!
! 与 gap_module_auto_array_modvar_dim（局部自动数组声明，走
! stmt_hir._decl_emit_var 路径）不同，本测试的维度挂在 dummy 参数上
! （REAL(8), INTENT(OUT) :: out(ncol)），其 CppArrayType.extents 的
! mangling 走 unit_hir.build_unit_params 路径。若修复只给局部自动数组
! 声明路径加 own-module 前缀（代理修法），本测试的维度仍会裸引用 ncol
! -> g++ 报 "'ncol' was not declared in this scope"（BUILD_FAIL）。
!
! Fortran: PASS (prints PASS)
! alforce: 修复前 BUILD_FAIL；修复后 PASS
      MODULE MIN_LSQ2
      IMPLICIT NONE
      INTEGER, SAVE :: ncol
      CONTAINS

      SUBROUTINE sub2(nvar, out)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: nvar
      REAL(8), INTENT(OUT) :: out(ncol)
      INTEGER :: i
      ncol = nvar
      DO i = 1, ncol
        out(i) = i * 1.0D0
      END DO
      END SUBROUTINE sub2

      END MODULE MIN_LSQ2

      PROGRAM TEST_MIN_LSQ2
      USE MIN_LSQ2
      REAL(8) :: arr(3)
      CALL sub2(3, arr)
      IF (ncol == 3 .AND. arr(3) == 3.0D0) THEN
        WRITE(*,*) 'PASS'
      ELSE
        WRITE(*,*) 'FAIL: ncol =', ncol
      END IF
      END PROGRAM TEST_MIN_LSQ2
