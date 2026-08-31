! gap_module_contains_scalar_local_fno_variant — 判别变体
! MODULE 内 CONTAINS 子程序带显式初始化的局部标量（F90 隐式 SAVE）。
!
! 区分两种修复假设的判别点：-fno-automatic/隐式 SAVE 的局部变量
! 必须提升为文件级 static（跨调用保留状态），而不是留在子程序体内
! 作为普通局部变量。真修复（hoist 到文件作用域）两次调用输出
! 1, 2；代理修法（保留局部声明或跳过 SAVE 标记）每次调用从 0 重启，
! 输出 1, 1，产生 DIFF。

      MODULE MIN_LSQ
      IMPLICIT NONE
      CONTAINS
      SUBROUTINE bump()
      IMPLICIT NONE
      INTEGER :: i = 0
      i = i + 1
      WRITE(*,*) 'i =', i
      END SUBROUTINE bump
      END MODULE MIN_LSQ

      PROGRAM TEST_MIN_LSQ
      USE MIN_LSQ
      CALL bump()
      CALL bump()
      END PROGRAM TEST_MIN_LSQ
