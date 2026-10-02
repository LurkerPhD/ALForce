! CONTAINS 子程序里的 ELSE IF 链必须闭合到宿主。
!
! 宿主 OUTER 把 K 交给它的 CONTAINS 子 INNER, INNER 用 IF / ELSE IF 链取值。
! 若 ELSE IF 链在降级成 lambda 时丢掉收尾, 宿主的花括号会落进错误的分支。
      PROGRAM P
      DOUBLE PRECISION D
      DOUBLE PRECISION OUTER
      EXTERNAL OUTER
      D = OUTER( 2 )
      WRITE(*,'(F8.2)') D
      END
      DOUBLE PRECISION FUNCTION OUTER( K )
      INTEGER K
      OUTER = INNER( K )
      RETURN
      CONTAINS
      DOUBLE PRECISION FUNCTION INNER( KK )
      INTEGER KK
      DOUBLE PRECISION X, Z
      Z = 5.0D0
      IF ( KK.EQ.1 ) THEN
         X = -Z
      ELSE IF ( KK.EQ.2 ) THEN
         X = Z
      END IF
      INNER = X
      RETURN
      END
      END
