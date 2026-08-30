      PROGRAM GAP_READ_LOOKAHEAD_BLANK_LINE_VARIANT
! gap_read_lookahead_blank_line_variant — 判别变体测试
! 与 gap_read_lookahead_blank_line 共享根因:read_builder 析构的
! look-ahead 探针何时才允许消费/回退一个字符。
!
! 本变体:上一张卡 1023 字符 + '\n' 恰好填满 read_builder 的
! 1023 字节记录缓冲,读取在中途停止、未消费行尾 '\n'。此时
! look-ahead 必须消费该 '\n' 才能停在记录边界,下一条 READ 才能
! 读到 TAILMARK。用 (A80) 读超长记录前 80 字符,字段宽度 < 256,
! 不依赖 (A) 整记录读入。
!
! 判别:代理修法"look-ahead 遇 '\n' 也回退"会让位置停在行尾 '\n'
! 之前,下一条 READ 读到空记录、TAILMARK 丢失 → FAIL。
! 权威修复(按"本次记录读取是否消费了行尾 '\n'"决定是否 look-ahead)
! 在此 PASS,在 gap_read_lookahead_blank_line(空行场景)也 PASS。
      IMPLICIT NONE
      INTEGER :: U, IOS, I
      CHARACTER(1023) :: BIG
      CHARACTER(10) :: SMALL
      CHARACTER(10) :: NEXT
      BIG = ' '
      DO I = 1, 1023
         BIG(I:I) = 'A'
      END DO
      OPEN(U, FILE='gap_read_lookahead_variant_cards.txt', STATUS='REPLACE')
      WRITE(U,'(A)') BIG
      WRITE(U,'(A)') 'TAILMARK'
      CLOSE(U)
      OPEN(U, FILE='gap_read_lookahead_variant_cards.txt', STATUS='OLD', ACTION='READ')
      READ(U,'(A80)',IOSTAT=IOS) SMALL
      IF (IOS /= 0) THEN
         PRINT *, 'RESULT: FAIL (first read)'
      ELSE
         READ(U,'(A)',IOSTAT=IOS) NEXT
         IF (IOS /= 0) THEN
            PRINT *, 'RESULT: FAIL (second read EOF)'
         ELSE IF (NEXT == 'TAILMARK') THEN
            PRINT *, 'RESULT: PASS'
         ELSE
            PRINT *, 'RESULT: FAIL (NEXT = ', NEXT, ')'
         ENDIF
      ENDIF
      CLOSE(U)
      END PROGRAM GAP_READ_LOOKAHEAD_BLANK_LINE_VARIANT
