C gap_fmt_slash_double_shift.f — 来源: benchmarks/NASTRAN-95/source/mis/inptt5.f
C   (label_550 读 matrix trailer: READ (INPUT,'(3I8,/,D26.17,6I8,2A4)'))
C 生产周期: dumod5  失败: DIFF (T01-23-1A — INPUTT5 读 FORTRAN 写的多块格式化 tape，
C   第 2 个数据块的 matrix trailer 字段错位 → TAPE ERROR / EOF → OQG1X 未恢复)
C 根因(已确认): src/runtime/io.h read_builder 的格式化读取在格式含 '/' 记录分隔
C   且 '/'-后第一条记录含 D 双精度编辑符时，记录切换后字段解析错位：
C   '/'-前记录 (3I8) 正常，但 '/'-后记录 (D26.17,6I8,2A4) 从错误位置开始解析，
C   D26.17 读到 0（应 1.0/2.0），后续 6I8 错位（读到的整数是下一行的），
C   2A4 字符为空。Fortran 参考输出每行字段完全正确。
C   (对照: read_fmt_slash.f 只测整数 I 格式的 '/' 分隔，D26.17 浮点路径未覆盖)
C Fortran: 通过 (编译并运行，两条记录字段全部正确)
C deepf2c: 失败 (DIFF，C++ 记录 2 的 D26.17 读到 0.0、整数错位、A4 为空)
      PROGRAM GAP_FMT_SLASH_DOUBLE
      CHARACTER*4 NM1, NM2
      INTEGER NC, JB, JE, C2, C3, C4, C5, C6, C7
      DOUBLE PRECISION DX
      OPEN (UNIT=15, FILE='gap_slash_double.dat', STATUS='UNKNOWN')
      WRITE (15,'(3I8)') 1, 2, 3
      WRITE (15,'(D26.17,6I8,2A4)') 1.0D0, 4, 5, 6, 7, 8, 9, 'N1'
      WRITE (15,'(3I8)') 10, 11, 12
      WRITE (15,'(D26.17,6I8,2A4)') 2.0D0, 13, 14, 15, 16, 17, 18,
     1     'N2'
      CLOSE (UNIT=15)
      OPEN (UNIT=15, FILE='gap_slash_double.dat', STATUS='OLD')
      READ (15,'(3I8,/,D26.17,6I8,2A4)') NC, JB, JE, DX, C2, C3,
     1     C4, C5, C6, C7, NM1, NM2
      WRITE (*,*) 'REC1: ', NC, JB, JE, DX, C2, C3, C4, C5, C6, C7,
     1     NM1, NM2
      READ (15,'(3I8,/,D26.17,6I8,2A4)') NC, JB, JE, DX, C2, C3,
     1     C4, C5, C6, C7, NM1, NM2
      WRITE (*,*) 'REC2: ', NC, JB, JE, DX, C2, C3, C4, C5, C6, C7,
     1     NM1, NM2
      CLOSE (UNIT=15, STATUS='DELETE')
      END
