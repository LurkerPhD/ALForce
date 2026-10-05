C gap_a4_read_short_record.f — 来源: benchmarks/NASTRAN-95/source/mis/nsinfo.f
C   (NSINFO JUMP=3, READ (LU,220) CARD / 220 FORMAT (20A4))
C 生产周期: baseline  失败: DIFF (D01-00-0A 标题页输出混入未初始化内存垃圾)
C 根因: src/runtime/io.h read_builder 的 A 格式读取，当外部文件记录短于
C   字段总宽度时，avail<=0 被强制设为 w，导致从 _record_buf 字符串 NUL
C   之后越界 memcpy 未初始化内存（栈指针垃圾）。Fortran 语义应为补空格
C   (PAD='YES' 默认)，CARD 剩余字应为空格而非垃圾。
C Fortran: 通过 (编译并运行，输出行尾为空格填充)
C alforce: 失败 (DIFF，C++ 输出行尾为越界读出的垃圾字节)
      PROGRAM GAP_A4_READ_SHORT
      INTEGER CARD(20)
      CHARACTER*80 LINE
C     写 58 字符短记录（NASINFO 第 169 行原文），20A4 字段共 80 字符
      LINE = 'INSTALLATION CENTER USER INFORMATION GIVEN IN THIS'
     1       // ' SECTION'
      OPEN (UNIT=11, FILE='gap_a4.dat', STATUS='UNKNOWN')
      WRITE (11,'(A)') LINE(1:58)
      REWIND (11)
      READ (11,'(20A4)') CARD
C     打印全部 20 个 A4 字：尾部应为空格，不能是垃圾字节
      WRITE (*,'(1X,20A4)') CARD
      CLOSE (11, STATUS='DELETE')
      END
