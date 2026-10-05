C     Test: Hollerith data in COMMON with DATA initialization  
C     Reproduces the COMMON /ASDBD/ and DATA initialization pattern
C     from asdmap.f. The key operation:
C       1. Initialize COMND array with DATA (Hollerith strings + codes)
C       2. Fill IDAT (COMMON array) with Hollerith data
C       3. Transfer IDAT to DMAP array
C       4. Match DMAP command against COMND
C
C     ALForce must: handle IMPLICIT INTEGER, COMMON binding with
C     array DATA init, and correct Hollerith comparison

      PROGRAM HOLLERITH_CMD
      IMPLICIT INTEGER (A-Z)
      DIMENSION COMND(2,5)
      COMMON /TESTCOM/ IDAT(50)
      DIMENSION DMAP(18,2)

C     Initialize COMND: pairs of (Hollerith name, integer code)  
      DATA COMND /4HSUBS ,1    , 4HRUN  ,2    ,
     1               4HENDD ,2    , 4HCOMB ,3    ,
     2               4HSOLV ,5    /

      DATA NCOM /5/

C     Fill IDAT with a RUN command (same pattern as asdmap.f)
      IDAT(1) = 4HRUN
      IDAT(2) = 4H    
      IDAT(3) = 2
      DO 10 I = 4, 18
          IDAT(I) = 0
   10 CONTINUE

C     Transfer IDAT to DMAP (same as asdmap.f's loop 140)  
      M = 0
      DO 20 J = 1, 1
      DO 20 I = 1, 18
          M = M + 1
          DMAP(I, J) = IDAT(M)
   20 CONTINUE

C     Match DMAP(1,1) against COMND (same as asdmap.f's loop 100)
      DO 30 I = 1, NCOM
          IF (DMAP(1,1) .EQ. COMND(1,I) .AND.
     1        DMAP(2,1) .EQ. COMND(2,I)) THEN
              WRITE (6,901) I, COMND(2,I)
              IF (COMND(2,I) .EQ. 2) THEN
                  PRINT *, 'PASS'
              ELSE
                  PRINT *, 'FAIL: wrong code'
              END IF
              GO TO 40
          END IF
   30 CONTINUE
      PRINT *, 'NO MATCH FOUND'
      PRINT *, 'DMAP(1,1)=', DMAP(1,1)
      DO 50 I = 1, NCOM
          WRITE (6,902) I, COMND(1,I), COMND(2,I)
   50 CONTINUE
   40 CONTINUE
  901 FORMAT(' MATCH: I=',I3,' CODE=',I3,' (expected CODE=2)')
  902 FORMAT(' COMND(1,',I3,')=',I20,' COMND(2,',I3,')=',I20)
      END
