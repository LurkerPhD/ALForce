! gap_module_array_slice_bare_ref — MODULE 内 CONTAINS 子程序对模块级
! ALLOCATABLE 数组做切片赋值时丢失模块前缀（BUILD_FAIL）
!
! `x(row+1:ncol) = r(pos:pos2)` / `r(pos:pos2) = 0.0D0` 中 r 是模块级
! ALLOCATABLE 数组，生成的 C++ 为 `x.slice(...) = r.slice({pos, pos2})`
! —— r 裸引用、未加 F2C_ABI_MODULE(lsq_mystran, r) 前缀，g++ 报
! "‘r’ was not declared in this scope"。标量元素访问 r(pos) 有前缀，
! 只有切片路径丢前缀。
! 复现自 LSQ_MYSTRAN.f90（MYSTRAN benchmark, Modules/）子程序 sing。

      MODULE MIN_LSQ
      IMPLICIT NONE
      INTEGER, SAVE :: ncol
      REAL(8), ALLOCATABLE, SAVE :: r(:)
      CONTAINS

      SUBROUTINE sub1(nvar)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: nvar
      INTEGER :: pos, pos2, row
      REAL(8) :: x(nvar)
      ncol = nvar
      ALLOCATE(r(ncol*(ncol-1)/2))
      r = 0.0D0
      DO row = 1, ncol
        IF (row < ncol) THEN
          pos = row
          pos2 = pos + ncol - row - 1
          x = 0.0D0
          x(row+1:ncol) = r(pos:pos2)
          r(pos:pos2) = 0.0D0
        END IF
      END DO
      WRITE(*,*) 'sub1 done'
      END SUBROUTINE sub1

      END MODULE MIN_LSQ

      PROGRAM TEST_MIN_LSQ
      USE MIN_LSQ
      CALL sub1(3)
      IF (SIZE(r) == 3) THEN
        WRITE(*,*) 'PASS'
      ELSE
        WRITE(*,*) 'FAIL: size(r) =', SIZE(r)
      END IF
      END PROGRAM TEST_MIN_LSQ
