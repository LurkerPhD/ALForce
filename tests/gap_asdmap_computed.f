C     Test: computed GOTO with correct ICOM/ICNEXT dispatch
C     This reproduces the exact pattern from asdmap.f where:
C       ICOM = ICNEXT  (label 400)
C       ...process...
C       ICNEXT = new_value  (label 760)
C       ...  
C       GO TO (labels), ICOM  (label 810 - should use old ICOM)
C
C     If the C++ code uses ICNEXT instead of ICOM for the dispatch,
C     the matching loop result is overwritten.

      PROGRAM TEST_GOTO
      IMPLICIT INTEGER (A-Z)
      DIMENSION COMND(2,5)
      DATA COMND /4HCMD1 ,1    , 4HCMD2 ,2    ,
     1               4HCMD3 ,3    , 4HCMD4 ,4    ,
     2               4HCMD5 ,5    /

      ICNEXT = 1
      CALL DISPATCH
      PRINT *, 'TEST PASSED'
      END

      SUBROUTINE DISPATCH
      IMPLICIT INTEGER (A-Z)
      DIMENSION CARD(20)
      DATA COMND /4HCMD1 ,1    , 4HCMD2 ,2    /
      
      ICNEXT = 1
C     Simulate label 400: ICOM = ICNEXT (current command)
  400 ICOM = ICNEXT
      
C     Simulate command processing, then match next command
      ICNEXT = 2
      GO TO 800
      
C     Label 800/810: dispatch based on ICOM (the CURRENT command)
  800 CONTINUE
      GO TO (100,200,300), ICOM

C     ICOM=1: first handler
  100 PRINT *, 'HANDLER 100 (ICOM=1) - CORRECT'
      RETURN
      
C     ICOM=2: second handler (would be wrong here)
  200 PRINT *, 'HANDLER 200 - WRONG'
      STOP 1
      
C     ICOM=3: third (error)
  300 PRINT *, 'HANDLER 300 - ERROR'
      STOP 2
      END
