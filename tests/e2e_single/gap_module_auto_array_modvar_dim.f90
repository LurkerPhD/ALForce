! gap_module_auto_array_modvar_dim — MODULE 内 CONTAINS 子程序的自动数组
! 维度引用模块级 SAVE 变量时丢失模块前缀（BUILD_FAIL）
!
! 自动数组（automatic array）`work(ncol)` 的维度是模块级 SAVE 变量 ncol，
! 生成的 C++ 中为 `f2c::arr<f2c_r8> work(ncol)` —— ncol 裸引用、未加
! F2C_ABI_MODULE(lsq_mystran, ncol) 前缀，g++ 报 "‘ncol’ was not declared
! in this scope"。维度引用 dummy 参数（如 work(nvar)）时正确，只有引用
! 模块级变量时才丢前缀。
! 复现自 LSQ_MYSTRAN.f90（MYSTRAN benchmark, Modules/）子程序 tolset/sing。

      MODULE MIN_LSQ
      IMPLICIT NONE
      INTEGER, SAVE :: ncol
      CONTAINS

      SUBROUTINE sub1(nvar)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: nvar
      INTEGER :: i
      REAL(8) :: work(ncol)
      ncol = nvar
      DO i = 1, ncol
        work(i) = i * 1.0D0
      END DO
      WRITE(*,*) 'sub1 done'
      END SUBROUTINE sub1

      END MODULE MIN_LSQ

      PROGRAM TEST_MIN_LSQ
      USE MIN_LSQ
      CALL sub1(3)
      IF (ncol == 3) THEN
        WRITE(*,*) 'PASS'
      ELSE
        WRITE(*,*) 'FAIL: ncol =', ncol
      END IF
      END PROGRAM TEST_MIN_LSQ
