! 列表读取必须认 Fortran 的 `D` 指数 (1.0D+01), 不认就会 fscanf 转换失败且不消费
! 字符 —— 表现为**挂起**或错值。
!
! 自包含: 把带 D 指数的记录写进临时文件再列表读回, **不需要 stdin**
! (e2e 的判词用 stdin=DEVNULL, 喂不了输入; 从 stdin 读的那个版本留 unit)。
      PROGRAM LDDEXP
      IMPLICIT NONE
      DOUBLE PRECISION X, Y, Z
      OPEN(UNIT=10, STATUS='replace', FILE='lddexp_tmp.txt')
      WRITE(10,'(A)') '1.0D+01 2.0D+00'
      WRITE(10,'(A)') '3.5D-02'
      CLOSE(10)
      OPEN(UNIT=10, STATUS='old', FILE='lddexp_tmp.txt')
      READ(10,*) X, Y
      READ(10,*) Z
      CLOSE(10)
      PRINT '(3F12.5)', X, Y, Z
      END
