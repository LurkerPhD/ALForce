C gap_read_record_sequence.f — 来源: benchmarks/NASTRAN-95/source/mis/ffread.f (label_80/200)
C   (case control 用 (10A8) 连续读多行后，bulk data 用 (94A1) 读下一行)
C 生产周期: baseline  失败: DIFF (D01-00-0A bulk data 读卡 EOF → CARD ERROR)
C 根因(已确认): src/runtime/io.h read_builder 的格式 spec 数组固定上限 32
C   (_parse_format_specs 用 `while (*s && n_specs < 32)` 截断)。格式 (94A1)
C   展开为 94 个 %1c (94 specs) 被截断为 32；读取第 33 个元素时 item_index(32)
C   >= n_specs(32) 触发格式回退 _read_next_record() → 读下一条记录 → EOF →
C   was_eof() 误判整个读取为 EOF。NASTRAN ffread 的 bulk data 读卡
C   `READ (IN,220,END=190) (CX(J),J=1,L94)` 即 (94A1)，故 D01-00-0A 读卡失败。
C   (10A8) 仅 10 specs < 32 正常，故 case control 成功。
C Fortran: 通过 (编译并运行，5 行 A8 后 A1 读第 6 行应为 ENDDATA)
C alforce: 失败 (DIFF，C++ 在 (94A1) 处误判 EOF 输出 EOF-UNEXPECTED)
      PROGRAM GAP_READ_RECORD_SEQ
      INTEGER CARD(10)
      CHARACTER*8 C8(10)
      CHARACTER*1 CX(94)
      CHARACTER*80 LINE
      INTEGER I
C     构造 6 行输入文件：5 行 80 字符 + 1 行 ENDDATA
      OPEN (UNIT=11, FILE='gap_seq.dat', STATUS='UNKNOWN')
      WRITE (11,'(A)') 'CARD1    '
      WRITE (11,'(A)') 'CARD2    '
      WRITE (11,'(A)') 'CARD3    '
      WRITE (11,'(A)') 'CARD4    '
      WRITE (11,'(A)') 'CARD5    '
      WRITE (11,'(A)') 'ENDDATA  '
      CLOSE (11)
C     用 (10A8) 连续读 5 行（模拟 case control）
      OPEN (UNIT=11, FILE='gap_seq.dat', STATUS='OLD')
      DO I = 1,5
        READ (11,'(10A8)') CARD
        WRITE (*,'(1X,10A8)') CARD
      ENDDO
C     用 (94A1) 读第 6 行（模拟 bulk data free-field 读卡）
      READ (11,'(94A1)',END=100) CX
      WRITE (*,'(1X,94A1)') CX
      GO TO 200
  100 WRITE (*,'(A)') 'EOF-UNEXPECTED'
      GO TO 200
  200 CLOSE (11, STATUS='DELETE')
      END
