C CODEGEN_CHECK
C 普通方向: USE 了模块的调用方仍必须够到模块过程(经 mangled 符号)。
C 实参取名 W(不是 V), 使上面那条 NOT 在合并文本里唯一。
      PROGRAM PUSER
      USE LA_XISNANX, ONLY: LA_ISNAN
      REAL W
      W = 1.0
      IF ( LA_ISNAN( W ) ) THEN
         WRITE(*,'(A)') 'T'
      ELSE
         WRITE(*,'(A)') 'F'
      END IF
      END
