C gap_do_digit_assignment.f — 来源: benchmarks/NASTRAN-95/source/mis/snpdf.f
C 生产 cycle: snpdf  失败: DIFF (D10-02-1A)
C
C 根因: deepf2c 将赋值目标为「DO 紧跟数字」的标识符(如 DO2、DO10、DO1)的赋值语句
C       误解析为 DO 循环头, 丢弃该赋值并生成多余的 while(true) 块, 使生成的 C++
C       中对应变量恒为 0 (static 零初始化)。
C       原始语句为  DO2 = ROY**2 + ROZ**2, 其中变量名 DO2 被当作 DO 循环头吞掉。
C
C Fortran: 通过 (DO2 = 3.0*3.0 + 4.0*4.0 = 25.0, 打印 RES= 25.0 / PASS)
C deepf2c: 失败 (DO2 赋值被丢弃 → do2 = 0.0, 打印 RES= 0.0 / FAIL)
      SUBROUTINE CALC (A, B, RES)
      DO2 = A*A + B*B
      RES = DO2
      RETURN
      END

      PROGRAM GAP_DO_DIGIT_ASSIGNMENT
      CALL CALC (3.0, 4.0, RES)
      WRITE (6,*) 'RES=', RES
      IF (RES .GT. 24.99 .AND. RES .LT. 25.01) THEN
        WRITE (6,*) 'PASS'
      ELSE
        WRITE (6,*) 'FAIL'
      ENDIF
      END
