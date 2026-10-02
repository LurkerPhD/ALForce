! 内部文件的列表读取 + `ERR=` : 末尾放一个坏 token, 必须走 ERR= 分支。
!
! 自包含(READ(STR,...) 从内部字符串读, 不碰 stdin) —— 另两条从 stdin 读的
! 留 unit (e2e 的判词用 stdin=DEVNULL, 喂不了输入)。
      PROGRAM LDINERR
      IMPLICIT NONE
      CHARACTER*5 STR
      REAL V1, V2
      STR = '20. *'
      V1 = -1.0
      V2 = -2.0
      READ(STR, *, ERR=10) V1, V2
      PRINT '(A)', 'OK'
      GOTO 20
   10 PRINT '(A)', 'ERR'
   20 CONTINUE
      END
