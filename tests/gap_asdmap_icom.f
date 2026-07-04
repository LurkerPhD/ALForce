C     Test: asdmap computed GOTO with ICOM/ICNEXT
C     Reproduces the label_400/760/800/810 flow in asdmap.f
C     
C     In asdmap.f, the flow is:
C       400 ICOM = ICNEXT
C       ...process command...
C       760 DO I = 2,NCOM: set ICNEXT, match card
C       800 check phase, possible ICNEXT change
C       810 GO TO (...), ICOM (uses OLD ICOM, not ICNEXT)
C
C     This test verifies that the dispatch at 810 correctly uses 
C     the value of ICOM (the current command), not ICNEXT (next).

      PROGRAM TEST_ICOM
      IMPLICIT INTEGER (A-Z)
      DIMENSION COMND(2,5)
      DIMENSION DMAP(3,5)
      
      DATA COMND /4HSUBS ,1    , 4HRUN  ,2    ,
     1               4HENDD ,2    , 4HCOMB ,3    ,
     2               4HSOLV ,5    /

      ICNEXT = 1

C     ----- SIMULATE LABEL 400 -----
  400 ICOM = ICNEXT
      PRINT *, 'LABEL 400: ICOM=', ICOM, ' ICNEXT=', ICNEXT

C     Simulate processing extras and matching next command (label 760)
C     Match RUN (index 2)
      ICNEXT = 2
      GO TO 800

C     ----- SIMULATE LABEL 800/810 -----
  800 CONTINUE
      PRINT *, 'LABEL 800: ICOM=', ICOM, ' ICNEXT=', ICNEXT
      GO TO (100,200,300,400,500), ICOM

  100 PRINT *, 'DISPATCHED TO: 100 (SUBS handler) - CORRECT'
      PRINT *, 'PASS'
      STOP
  200 PRINT *, 'DISPATCHED TO: 200 (RUN handler) - WRONG'
      PRINT *, 'FAIL: used ICNEXT value instead of ICOM'
      STOP
  300 PRINT *, 'DISPATCHED TO: 300 (wrong)'
      STOP
  499 PRINT *, 'DISPATCHED TO: 400 (wrong)'
      STOP
  500 PRINT *, 'DISPATCHED TO: 500 (wrong)'
      STOP
      END
