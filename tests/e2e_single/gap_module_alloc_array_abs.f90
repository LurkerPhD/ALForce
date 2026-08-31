! gap_module_alloc_array_abs — MODULE 内 CONTAINS 子程序对模块级 ALLOCATABLE
! 数组调用 ABS 内建函数时，生成的 C++ 无匹配重载（BUILD_FAIL）
!
! 模块级 `REAL(8), ALLOCATABLE, SAVE :: d(:)` 是 fortran_array 类型，
! 子程序内 `work = SQRT(ABS(d))` 生成 `f2c::abs(F2C_ABI_MODULE(mod, d))`，
! 但 runtime 的 abs 只提供 f2c::arr<T,N> 重载（array_intrinsics_v2.h），
! fortran_array 无对应重载，g++ 报 "no matching function for call to
! 'abs(f2c::fortran_array<double, 1>&)'"。
! 复现自 LSQ_MYSTRAN.f90（MYSTRAN benchmark, Modules/）子程序 tolset/sing
! 中的 `work = SQRT(ABS(d))`。

      MODULE MIN_LSQ
      IMPLICIT NONE
      REAL(8), ALLOCATABLE, SAVE :: d(:)
      CONTAINS

      SUBROUTINE sub1(nvar)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: nvar
      REAL(8) :: work(nvar)
      ALLOCATE(d(nvar))
      d = 0.0D0
      work = SQRT(ABS(d))
      WRITE(*,*) 'sub1 done'
      END SUBROUTINE sub1

      END MODULE MIN_LSQ

      PROGRAM TEST_MIN_LSQ
      USE MIN_LSQ
      CALL sub1(3)
      IF (ALLOCATED(d)) THEN
        WRITE(*,*) 'PASS'
      ELSE
        WRITE(*,*) 'FAIL: d not allocated'
      END IF
      END PROGRAM TEST_MIN_LSQ
