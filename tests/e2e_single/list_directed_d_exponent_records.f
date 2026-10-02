! 列表读取必须跨记录边界连续取数(304/305/306 在三条记录里, 连续三个 READ 各取一条)。
!
! 自包含: 自己用 STATUS='replace' 写临时文件再读回, **不需要 stdin**。
! (另一个版本从 stdin 读, 而 e2e 的判词用 stdin=DEVNULL, 喂不了输入, 那个留 unit。)
      PROGRAM LDREC
      IMPLICIT NONE
      INTEGER R1, R2, R3
      OPEN(UNIT=10, STATUS='replace', FILE='ldrec_tmp.txt')
      WRITE(10,*) 304
      WRITE(10,*) 305
      WRITE(10,*) 306
      CLOSE(10)
      OPEN(UNIT=10, STATUS='old', FILE='ldrec_tmp.txt')
      READ(10,*) R1
      READ(10,*) R2
      READ(10,*) R3
      CLOSE(10)
      PRINT '(A,3(1X,I0))', 'R', R1, R2, R3
      END
