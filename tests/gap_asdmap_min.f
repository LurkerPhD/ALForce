      PROGRAM ASDMAP_MIN
      IMPLICIT INTEGER (A-Z)
      COMMON /ASDBD/ IRDM, NRDM, IDAT(50)
      DIMENSION COMND(2,5), DMAP(18,5)
      DATA COMND /4HSUBS ,1    , 4HRUN  ,2    ,
     1               4HENDD ,2    , 4HCOMB ,3    ,
     2               4HSOLV ,5    /

C Set up ASDBD with a RUN command
      IRDM = 1
      NRDM = 1
      IDAT(1) = 4HRUN
      IDAT(2) = 4H    
      IDAT(3) = 2
      DO 10 I = 4, 18
          IDAT(I) = 0
   10 CONTINUE

C Transfer IDAT to DMAP (same as asdmap.f label 610)  
      M = IRDM - 1
      DO 20 J = 1, NRDM
      DO 20 I = 1, 18
          M = M + 1
          DMAP(I,J) = IDAT(M)
   20 CONTINUE

C Match DMAP command against COMND (same as asdmap.f label 760)
      DO 30 I = 2, 5
          ICNEXT = I
          IF (DMAP(1,1) .EQ. COMND(1,I) .AND.
     1        DMAP(2,1) .EQ. COMND(2,I)) GO TO 800
   30 CONTINUE
      PRINT *, 'FAIL: no match found'
      STOP

  800 CONTINUE
C Dispatch based on ICOM (simulating stale ICOM from asdmap.f)
      ICOM = 1
      GO TO (100,200,300,400,500), ICOM

  100 PRINT *, 'PASS: matched command ICNEXT=', ICNEXT
      STOP
  200 PRINT *, 'FAIL: ICNEXT=', ICNEXT, ' but dispatched to RUN'
      STOP
  300 PRINT *, 'WRONG'
      STOP
  400 PRINT *, 'WRONG'  
      STOP
  500 PRINT *, 'WRONG'
      STOP
      END
