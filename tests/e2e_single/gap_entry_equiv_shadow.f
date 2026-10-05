C gap_entry_equiv_shadow.f
C 来源: benchmarks/NASTRAN-95/source/mis/na12if.f (SUBROUTINE NA12IF + ENTRY NK12IF)
C 生产周期: na12if  失败: DIFF (D01-06-2A, 输入卡解析全乱)
C
C 根因 (lowering 对 ENTRY 共享变量的处理):
C   ENTRY 段的 DO 循环变量 I 与 EQUIVALENCE (I,J) 的成员 I 同名。
C   --fno-automatic 下 EQUIVALENCE 成员 I 被提升为文件级 static f2c_integer i,
C   但 ENTRY 段 DO 循环变量 I 被生成为函数局部 f2c_integer i, 遮蔽 static i:
C     f2c::sscanf(next, "(I12)"), i;   ! 写入局部 i
C     j = i;                           ! 读取 static i (保持 0)
C   → READ 解码值丢失, J 返回 0 而非 123。
C   Fortran 语义: EQUIVALENCE 使 I 与 J 共享同一存储, READ 写入 I 后
C   J 必读 123 (整数断言, 无浮点 reinterpret, 无 denormal)。
C
C Fortran:   通过 (I=123, J=123 → PASS)
C alforce:   失败 (DIFF: J=0, 打印 FAIL)
C NEEDS_FNO_AUTOMATIC
      SUBROUTINE GAPDEC2(*,N,B,INT)
      CHARACTER*12 NEXT
      EQUIVALENCE (I,J)
      IF (N .GT. 12) GO TO 150
      GO TO 20
      ENTRY GAPDEC1(*,N,B,INT)
      IF (N .GT. 12) GO TO 150
      DO 15 I=1,N
   15 CONTINUE
   20 NEXT = '123'
      IF (INT .GE. 1) GO TO 100
      READ (NEXT,90) I
   90 FORMAT (I12)
  100 WRITE (*,*) 'I=',I,'J=',J
      IF (I .EQ. 123 .AND. J .EQ. 123) THEN
          PRINT *, 'PASS'
      ELSE
          PRINT *, 'FAIL'
      END IF
      RETURN
  150 B=0.
      RETURN 1
      END
      PROGRAM GAPMAIN
      REAL B
      INTEGER INT
      B = 0.0
      INT = 0
      CALL GAPDEC1 (*999, 3, B, INT)
      STOP
  999 PRINT *, 'ALT RETURN'
      END
