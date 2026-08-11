C gap_formatted_read_common.f — 来源: benchmarks/NASTRAN-95/source/mis/inptt5.f
C   (INPUTT5 560 段, READ (INPUT,560) K,J,J,DX,COL,ROW,FORM,TYPE,MAX,DENS,
C    FN / 560 FORMAT (3I8,/,D26.17,6I8,2A4) — 目标变量是 COMMON /INPUT5/
C    MCB,COL,ROW,FORM,TYPE,MAX,DENS 成员)
C 生产周期: inptt4  失败: DIFF (T01-23-1A, INPUTT5 把 MYFOOT 矩阵误判为 TABLE)
C 根因: src/runtime/io.h read_builder::operator,(T&) 的 formatted READ 路径
C   只对 is_integral/is_floating_point 的裸类型做字段解析；COMMON 成员在
C   deepf2c 中声明为 common_ref<f2c_integer>（is_integral=false），整数解析
C   分支不执行，值保持 0。unformatted 路径有 common_ref 特化，formatted
C   路径漏了 → 从 tape 读回的矩阵头字段全部为 0 → DENS=0,TYPE=0 被误判为
C   TABLE 走 TABLEV 分支。
C Fortran: 通过 (COL=48, ROW=66 正确读入 COMMON)
C deepf2c: 失败 (DIFF，C++ 读回 COL=0, ROW=0)
      PROGRAM GAP_FMT_READ_COMMON
      INTEGER COL,ROW
      COMMON /MYCOM/ COL,ROW
C     写格式化记录 (2I8)，再从 COMMON 变量读回
      OPEN (UNIT=16, FILE='gap_fmt_read.dat', STATUS='UNKNOWN')
      WRITE (16,'(2I8)') 48, 66
      CLOSE (16)
      OPEN (UNIT=16, FILE='gap_fmt_read.dat', STATUS='OLD')
      READ (16,'(2I8)') COL,ROW
      CLOSE (16, STATUS='DELETE')
      PRINT *,'COL=',COL,' ROW=',ROW
      IF (COL.EQ.48 .AND. ROW.EQ.66) THEN
        PRINT *,'PASS: gap_formatted_read_common'
      ELSE
        PRINT *,'FAIL: formatted read into COMMON variable'
      ENDIF
      END
