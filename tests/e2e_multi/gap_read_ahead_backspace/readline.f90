! gap_read_ahead_backspace — readline.f90 (native Fortran, 不转换)
! 模拟 MYSTRAN LOADB.f90 中未转换的 READ_BDF_LINE:
! 固定宽 formatted READ, 经 gfortran runtime 消费记录 (带 read-ahead 缓冲)。
      SUBROUTINE READ_LINE(UNIT, LINE, IOCHK)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: UNIT
      CHARACTER(80), INTENT(OUT) :: LINE
      INTEGER, INTENT(OUT) :: IOCHK
      READ(UNIT,'(A)',IOSTAT=IOCHK) LINE
      END SUBROUTINE READ_LINE
