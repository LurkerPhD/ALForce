      PROGRAM GAP_READ_LOOKAHEAD_BLANK_LINE
! gap_read_lookahead_blank_line — 来源: benchmarks/MYSTRAN/Source/LK1/L1A/LOADB.f90
! 生产周期: L1A/LOADB  失败: DIFF (SB-RBE2-02-CBAR-03.DAT: 21 diffs)
! Fortran:   通过 (编译并运行, 自检 PASS)
! alforce:   失败 (DIFF: RBE2 第二张卡被吞, 卡片流错位 -> DOF 归属错误)
!
! 模拟 LOADB 的 Bulk Data 读卡循环 + NEXTC 续行检查:
!   主循环读卡 -> 若卡名是 RBE2 则做续行检查: 读下一行, 非续行则
!   BACKSPACE 回退供主循环重读。正确行为是依次读到:
!     RBE2(30203), RBE2(30713), (空行被当续行消费), FORCE, EOF
!
! 根因: alforce 的 read_builder 析构做 look-ahead fgetc: 当"下一记录是
!   空行"时, 该 fgetc 把空行的 '\n' 当成当前记录的行尾并消费掉,
!   ftell 越过记录边界; 后续 BACKSPACE 从错误位置回退 -> RBE2(30713)
!   被吞, 主循环读到空行 -> TAGS = RBE2, 空, FORC, EOF -> FAIL。
      IMPLICIT NONE
      INTEGER, PARAMETER :: U = 8
      CHARACTER(80) :: CARD1
      INTEGER :: ICONT, I, IOCHK
      INTEGER :: NREAD
      CHARACTER(4) :: TAGS(4)
      IOCHK = 0

      ! Build a 4-line bulk data file (blank line after RBE2 30713)
      OPEN(9, FILE='gap_read_lookahead_cards.txt', STATUS='REPLACE')
      WRITE(9,'(A)') 'RBE2    30203   103     126     102'
      WRITE(9,'(A)') 'RBE2    30713   103     126     113'
      WRITE(9,'(A)') ''
      WRITE(9,'(A)') 'FORCE   1       113             3.      0.      1.      0.'
      CLOSE(9)

      OPEN(U, FILE='gap_read_lookahead_cards.txt', STATUS='OLD', ACTION='READ')

      ! Main bulk-data read loop (LOADB bdf DO loop)
      NREAD = 0
      DO I = 1, 4
         CALL READ_LINE(U, CARD1, IOCHK)
         IF (IOCHK /= 0) THEN
            NREAD = NREAD + 1
            TAGS(NREAD) = 'EOF'
            EXIT
         ENDIF
         NREAD = NREAD + 1
         TAGS(NREAD) = CARD1(1:4)
         IF (TAGS(NREAD) == 'RBE2') THEN
            ! NEXTC continuation check loop (as in BD_RBE2)
            DO
               CALL NEXT_OR_BACK(U, ICONT)
               IF (ICONT == 0) EXIT
            END DO
         ENDIF
      END DO
      CLOSE(U)

      PRINT *, 'NREAD =', NREAD
      PRINT *, 'TAGS  =', (TAGS(I), I = 1, NREAD)
      IF (NREAD == 4) THEN
         IF (TAGS(1) == 'RBE2') THEN
            IF (TAGS(2) == 'RBE2') THEN
               IF (TAGS(3) == 'FORC') THEN
                  IF (TAGS(4) == 'EOF') THEN
                     PRINT *, 'RESULT: PASS'
                  ELSE
                     PRINT *, 'RESULT: FAIL'
                  ENDIF
               ELSE
                  PRINT *, 'RESULT: FAIL'
               ENDIF
            ELSE
               PRINT *, 'RESULT: FAIL'
            ENDIF
         ELSE
            PRINT *, 'RESULT: FAIL'
         ENDIF
      ELSE
         PRINT *, 'RESULT: FAIL'
      ENDIF

      CONTAINS

      SUBROUTINE READ_LINE(UNIT, LINE, IOCHK)
! Simulates LOADB.f90 READ_BDF_LINE: fixed-width formatted read.
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: UNIT
      CHARACTER(80), INTENT(OUT) :: LINE
      INTEGER, INTENT(OUT) :: IOCHK
      READ(UNIT,'(A)',IOSTAT=IOCHK) LINE
      END SUBROUTINE READ_LINE

      SUBROUTINE NEXT_OR_BACK(UNIT, ICONT)
! Simulates NEXTC.f90: reads the next line; a non-continuation line
! (NEWTAG /= OLDTAG) is BACKSPACEd so the main loop re-reads it.
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: UNIT
      INTEGER, INTENT(OUT) :: ICONT
      CHARACTER(80) :: TCARD
      CHARACTER(4) :: OLDTAG, NEWTAG
      INTEGER :: IOCHK

      ICONT = 0
      OLDTAG = '    '          ! parent card field 10: blank here
      CALL READ_LINE(UNIT, TCARD, IOCHK)
      IF (IOCHK /= 0) RETURN   ! EOF: no next line
      NEWTAG = TCARD(1:4)
      IF (NEWTAG == OLDTAG) THEN
         ICONT = 1
      ELSE
         BACKSPACE(UNIT)       ! non-continuation: rewind for next loop read
      ENDIF
      END SUBROUTINE NEXT_OR_BACK

      END PROGRAM GAP_READ_LOOKAHEAD_BLANK_LINE
