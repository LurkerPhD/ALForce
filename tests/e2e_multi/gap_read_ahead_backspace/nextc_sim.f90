! gap_read_ahead_backspace — nextc_sim.f90 (被 alforce 转换为 C++)
! 模拟 NEXTC0 的续行判定语义 (NEXTC0.f90 第 112-132 行):
!   1. 读下一行 (经 native Fortran READ_LINE, 即 READ_BDF_LINE)
!   2. NEWTAG = 下一行第 1 字段, OLDTAG = 父卡第 10 字段 (本例无续行, 恒空)
!   3. NEWTAG /= OLDTAG -> 非续行 -> BACKSPACE(UNIT) 回退该行
!
! alforce 转换后 BACKSPACE 变为 f2c::backspace, 对 gfortran 打开的 unit
! 回退失效, 卡片流错位。
      SUBROUTINE NEXT_OR_BACK(UNIT, ICONT)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: UNIT
      INTEGER, INTENT(OUT) :: ICONT
      CHARACTER(80) :: TCARD
      CHARACTER(4) :: OLDTAG, NEWTAG
      INTEGER :: IOCHK

      ICONT = 0
      OLDTAG = '    '          ! 父卡第 10 字段: 无续行卡恒为空
      CALL READ_LINE(UNIT, TCARD, IOCHK)
      IF (IOCHK /= 0) RETURN   ! EOF: 无下一行, 不回退
      NEWTAG = TCARD(1:4)
      IF (NEWTAG == OLDTAG) THEN
         ICONT = 1
      ELSE
         BACKSPACE(UNIT)       ! 非续行: 回退, 供下一轮重读
      ENDIF
      END SUBROUTINE NEXT_OR_BACK
