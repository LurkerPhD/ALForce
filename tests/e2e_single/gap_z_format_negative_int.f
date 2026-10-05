C gap_z_format_negative_int.f — 来源: benchmarks/NASTRAN-95/source/mds/numtyp.f
C 生产周期: numtyp  失败: DIFF (T01-24-1A, retried 3x)
C
C 根因: numtyp.f 用内部 WRITE (WORD,'(Z8)') IVALUE 把整数位模式转成
C       十六进制字符, 再按 BYTE 内容判断类型 (BYTE(1)='FF' → 整数等)。
C       alforce runtime 的 fortran_marker_to_string (src/runtime/write.h)
C       Z 分支对 4 字节整数做 `(unsigned long long)(int64_t)val` 符号扩展:
C       int32 -1 → 0xFFFFFFFFFFFFFFFF (16 位十六进制), 超过 Z8 宽度 8
C       → 返回 w 个星号 "********" (Fortran 宽度不足应输出星号, 但 gfortran
C       在 i4 下 Z8 对 INTEGER*4 -1 输出 "FFFFFFFF", 宽度足够)。
C       numtyp 中 BYTE(1)='**' (0x2A 0x2A) < '1F' (0x31 0x46) → 落入
C       DO 100 循环的 <'1F' 分支 → 误判为 REAL (NUMTYP=2) → prtprm 用
C       E14.6 打印 -1 的位模式 → NaN。gfortran 基线判为整数 → 打印 -1。
C       (T01-24-1A: ALWAYS/JUMPPLOT/NOGRAV/NOMGG/GRDPNT 等 -1 参数全部
C       从整数变成 NaN → 14 处 DIFF)
C
C Fortran:   通过 (输出 NUMTYP(-1)= 1)
C alforce:   失败 (DIFF, C++ 输出 NUMTYP(-1)= 2)
      PROGRAM GAP_Z_FORMAT_NEGATIVE_INT
      CHARACTER*2 BYTE(4)
      CHARACTER*8 WORD
      EQUIVALENCE (BYTE, WORD)
      INTEGER IVALUE
      INTEGER N
      IVALUE = -1
      IF (IVALUE .EQ. 0) THEN
         N = 0
      ELSE
         WRITE (WORD, 2000) IVALUE
         IF (BYTE(1) .EQ. '  ' .OR. BYTE(1) .EQ. '00') THEN
            N = 1
         ELSE IF ((BYTE(1).EQ.'07'.OR.BYTE(1).EQ.' 7') .AND.
     &            BYTE(2).EQ.'FF' .AND. BYTE(3).EQ.'FF' .AND.
     &            BYTE(4).EQ.'FF') THEN
            N = 1
         ELSE IF (BYTE(1).EQ.'7F' .AND. BYTE(2).EQ.'FF' .AND.
     &            BYTE(3).EQ.'FF' .AND. BYTE(4).EQ.'FF') THEN
            N = 1
         ELSE IF (BYTE(1) .EQ. 'FF') THEN
            N = 1
         ELSE
            N = 2
         END IF
      END IF
      WRITE (*,*) 'NUMTYP(-1)=', N
 2000 FORMAT(Z8)
      END
