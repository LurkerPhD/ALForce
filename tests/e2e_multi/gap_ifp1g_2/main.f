c     gap_ifp1g_2/main.f — 驱动: 调用 IFP1G 验证 CASE 数组按引用传递
      PROGRAM MAIN
      INTEGER ARR(200,2)
      INTEGER ITYPE, ISUB1
      ITYPE = 0
      ISUB1 = 1
      ARR(1,1) = 0
      CALL IFP1G (ITYPE, ARR, ISUB1)
      PRINT *, 'ITYPE =', ITYPE, ' (expected 123)'
      IF (ITYPE .EQ. 123) THEN
         PRINT *, 'PASS'
      ELSE
         PRINT *, 'FAIL'
      END IF
      END
