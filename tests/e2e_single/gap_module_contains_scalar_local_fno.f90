! NEEDS_FNO_AUTOMATIC
! gap_module_contains_scalar_local_fno — MODULE 内 CONTAINS 子程序的标量局部变量
! 在 --fno-automatic 模式下丢失声明（BUILD_FAIL）
!
! --fno-automatic 时普通子程序的局部变量会被提升为 static（正确），
! 但 MODULE 内 CONTAINS 子程序的标量局部变量声明被直接丢弃：
! 生成的 C++ 中 `for (i = 1; ...)` 引用的 i 无任何声明，编译失败。
! 复现自 LSQ_MYSTRAN.f90（MYSTRAN benchmark, Modules/）。

      MODULE MIN_LSQ
      IMPLICIT NONE
      INTEGER, SAVE :: ncol
      CONTAINS
      SUBROUTINE sub1(nvar)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: nvar
      INTEGER :: i
      ncol = nvar
      DO i = 1, ncol
        WRITE(*,*) 'i =', i
      END DO
      END SUBROUTINE sub1
      END MODULE MIN_LSQ

      PROGRAM TEST_MIN_LSQ
      USE MIN_LSQ
      INTEGER :: expect, i
      LOGICAL :: ok = .true.
      CALL sub1(3)
      expect = 0
      DO i = 1, 3
        expect = expect + i
      END DO
      IF (ncol /= 3) THEN
        WRITE(*,*) 'FAIL: ncol =', ncol
        ok = .false.
      END IF
      IF (expect /= 6) THEN
        WRITE(*,*) 'FAIL: expect =', expect
        ok = .false.
      END IF
      IF (ok) THEN
        WRITE(*,*) 'PASS'
      END IF
      END PROGRAM TEST_MIN_LSQ
