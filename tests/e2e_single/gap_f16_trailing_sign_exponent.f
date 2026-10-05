C gap_f16_trailing_sign_exponent.f — 来源: benchmarks/MYSTRAN/Source/LK1/L1U/R8FLD.f90
C   (R8FLD: READ(JCARDI,'(F16.0)',IOSTAT=IOCHK) R8INP)
C 生产周期: MYSTRAN stem L1U/R8FLD  失败: FAIL 105_one_statsub.bdf (21 diffs)
C   全部 21 diffs 均为 *ERROR 1702: FORMAT ERROR IN FIELD N OF PREVIOUS CARD
C   (CRDERR 因 IERRFL(IFLD)='Y' 打印)，后续求解输出整体缺失。
C 根因: NASTRAN 卡片 REAL 字段使用尾随符号指数（如 '2.5+1' = 2.5e1、
C   '3.0-2' = 3.0e-2、'1.21490661621-4'）。Fortran F 编辑符输入按标准
C   接受该形式（gfortran IOSTAT=0）；alforce 生成的 C++ 在
C   src/runtime/io.h read_builder 中用 strtod 解析，strtod 在尾随符号处
C   停止且其后仍有非空格 → complete=false → read_error → IOSTAT/=0 →
C   R8FLD 置 IERRFL(IFLD)='Y' → CRDERR 报 1702 格式错误。
C Fortran: 通过 (全部字段 IOSTAT=0，值正确，输出 PASS)
C alforce: 失败 (DIFF，尾随符号指数字段 IOSTAT/=0)
      PROGRAM GAP_F16_TRAILING_SIGN_EXP
      IMPLICIT NONE
      INTEGER :: IOCHK, NFAIL
      REAL(8) :: R8INP
      NFAIL = 0

C 尾随 '+' 指数: '2.5+1' == 2.5e1
      CALL RD8('2.5+1  ', IOCHK, R8INP)
      WRITE(*,*) 'case1: iochk=', IOCHK, ' val=', R8INP
      IF (IOCHK /= 0 .OR. ABS(R8INP - 2.5D1) > 1.0D-9)
     1   NFAIL = NFAIL + 1

C 尾随 '-' 指数: '3.0-2' == 3.0e-2
      CALL RD8('3.0-2  ', IOCHK, R8INP)
      WRITE(*,*) 'case2: iochk=', IOCHK, ' val=', R8INP
      IF (IOCHK /= 0 .OR. ABS(R8INP - 3.0D-2) > 1.0D-9)
     1   NFAIL = NFAIL + 1

C 控制组: 普通带小数点字段
      CALL RD8('1.0    ', IOCHK, R8INP)
      WRITE(*,*) 'case3: iochk=', IOCHK, ' val=', R8INP
      IF (IOCHK /= 0 .OR. ABS(R8INP - 1.0D0) > 1.0D-9)
     1   NFAIL = NFAIL + 1

C 控制组: 全空字段按 BN 规则读为 0，IOSTAT=0
      CALL RD8('        ', IOCHK, R8INP)
      WRITE(*,*) 'case4: iochk=', IOCHK, ' val=', R8INP
      IF (IOCHK /= 0 .OR. ABS(R8INP - 0.0D0) > 1.0D-9)
     1   NFAIL = NFAIL + 1

      IF (NFAIL == 0) THEN
         WRITE(*,*) 'PASS: all F16.0 fields parsed'
      ELSE
         WRITE(*,*) 'FAIL: ', NFAIL, ' field(s) misparsed'
      ENDIF
      END PROGRAM

      SUBROUTINE RD8 ( JCARDI, IOCHK, R8INP )
      IMPLICIT NONE
      CHARACTER(LEN=*), INTENT(IN) :: JCARDI
      INTEGER, INTENT(OUT)         :: IOCHK
      REAL(8), INTENT(OUT)         :: R8INP
      READ(JCARDI,'(F16.0)',IOSTAT=IOCHK) R8INP
      END SUBROUTINE RD8
