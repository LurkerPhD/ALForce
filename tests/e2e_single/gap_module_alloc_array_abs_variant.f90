! gap_module_alloc_array_abs_variant — 判别变体:与 gap_module_alloc_array_abs
! 同构的模块级 ALLOCATABLE 数组,但用不同的元素级内建链 SIN(COS(d))。
! 若修复是"只给 ABS / SQRT 各加一个数组重载"(per-intrinsic 补丁),SIN 和
! COS 仍无数组重载,本变体 BUILD_FAIL;权威修复是通用元素化 —— 元素级内建的
! 数组语义是逐元素(f2c::ido 展开,铁律 0),任何元素级内建链都被覆盖。
!
! 生成 `work = SIN(COS(d))`(d 是 f2c::fortran_array),必须展开为
! `f2c::ido(1, f2c::size(d), [&](int _i){ return std::sin(std::cos(d(_i))); })`。

      MODULE MIN_LSQ_V
      IMPLICIT NONE
      REAL(8), ALLOCATABLE, SAVE :: d(:)
      CONTAINS

      SUBROUTINE sub1(nvar)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: nvar
      REAL(8) :: work(nvar)
      ALLOCATE(d(nvar))
      d = 0.5D0
      work = SIN(COS(d))
      WRITE(*,*) 'sub1 done'
      END SUBROUTINE sub1

      END MODULE MIN_LSQ_V

      PROGRAM TEST_MIN_LSQ_V
      USE MIN_LSQ_V
      CALL sub1(3)
      IF (ALLOCATED(d)) THEN
        WRITE(*,*) 'PASS'
      ELSE
        WRITE(*,*) 'FAIL: d not allocated'
      END IF
      END PROGRAM TEST_MIN_LSQ_V
