! gap_char_len_arith_expr_multiplier.f90 — 来源: benchmarks/MYSTRAN/Source/LK1/L1U/MKCARD.f90
! 生产周期: L1U/MKCARD  失败: DIFF (103_one_subcase.bdf, 21 diffs)
!
! 根因: parser 解析 CHARACTER 长度说明符 LEN=10*JCARD_LEN 时丢失乘数。
!       _parse_len_value 先读入字面量 10 作为长度，随后 _parse_paren_length
!       的循环把 '*JCARD_LEN' 当作另一个说明符处理，char_len 被覆盖为 0 并
!       设置 length_name="jcard_len"；CharLenResolutionPass 将其解析为
!       JCARD_LEN=16。MKCARD 的 CARD 形参是 CHARACTER(LEN=10*JCARD_LEN)=160
!       字符，但生成的 C++ 声明为 f2c::fstring<16>；write_substr 对 >16 的
!       位置被钳制为 no-op，字段 2-10 从不写入 CARD，导致调用方读到的 CARD
!       内容错位（GRID 卡片字段 2 读到小数点 → ERROR 1700），与基准测试
!       103_one_subcase.bdf 的 21 处 DIFF 一致。
!       字面量 CHARACTER(LEN=160) 生成 fstring<160> 正确，仅算术表达式形式失败。
!
! Fortran:   通过 (编译并运行，自检输出 PASSED)
! alforce:   失败 (生成的 C++ 中 CARD 被降为 fstring<16>，运行输出 FAILED → DIFF)
      MODULE GAP_CHAR_LEN_MOD
      INTEGER, PARAMETER :: JCARD_LEN = 16
      END MODULE GAP_CHAR_LEN_MOD

      SUBROUTINE GAP_CHAR_LEN_COPY ( JCARD, CARD )
      USE GAP_CHAR_LEN_MOD, ONLY : JCARD_LEN
      CHARACTER(LEN=*), INTENT(IN)    :: JCARD(10)
      CHARACTER(LEN=10*JCARD_LEN), INTENT(OUT) :: CARD
      INTEGER :: I, K1, K2
      CARD(1:) = ' '
      DO I=1,10
         K1 = JCARD_LEN*(I-1) + 1
         K2 = K1 + JCARD_LEN - 1
         CARD(K1:K2) = JCARD(I)(1:JCARD_LEN)
      ENDDO
      END SUBROUTINE GAP_CHAR_LEN_COPY

      PROGRAM GAP_CHAR_LEN_ARITH_EXPR_MULTIPLIER
      USE GAP_CHAR_LEN_MOD, ONLY : JCARD_LEN
      CHARACTER(LEN=JCARD_LEN) :: JCARD(10)
      CHARACTER(LEN=10*JCARD_LEN) :: CARD
      INTEGER :: I
      DO I=1,10
         JCARD(I) = '1234567890123456'
      ENDDO
      CARD = ' '
      CALL GAP_CHAR_LEN_COPY(JCARD, CARD)
      IF (CARD(33:48) == '1234567890123456') THEN
         WRITE(*,*) 'GAP CHAR LEN ARITH EXPR MULTIPLIER PASSED'
      ELSE
         WRITE(*,*) 'GAP CHAR LEN ARITH EXPR MULTIPLIER FAILED'
      ENDIF
      END PROGRAM
