C gap_wh_dumod5.f — Source: benchmarks/NASTRAN-95/source/mis/dumod5.f
C Siege cycle: dumod5  Failure: DIFF (T01-23-1A)
C Fortran:   OK (compile & run)
C alforce:   FAIL (<BUILD_FAIL|DIFF>)
C
C Feature: dumod5 uses multiple COMMON blocks, WRITE(NOUT, fmt) with
C leading-'0' FORMAT, static arrays initialized via DATA, and
C OPEN(UNIT,FILE=char_array(subscript)) pattern.
C The line-shift diff in T01-23-1A output is triggered by the
C STATIC SAVE array re-initialization — alforce emits the DATA
C assignment WITHOUT a one-time guard, so the save array is
C re-initialized every call instead of only on first call.
      PROGRAM GAP_WH_DUMOD5
      COMMON /SYSTEM/ IBUF, NOUT, DUMM(88), LPCH
      COMMON /BLANK / P(5), Q, R
      COMMON /DSNAME/ DSNAMES(89)
      CHARACTER*80 DSNAMES
      INTEGER P, Q, R, NOUT
      INTEGER I, J
      INTEGER SAVE(2,5)
      DATA NOUT /6/
      DATA SAVE /10*0/
      DATA P /1,2,3,4,5/
      DATA Q,R /6,7/
      DO I = 1, 5
        P(I) = I * 10
      END DO
      Q = 99
      R = 88
      WRITE(NOUT, 10)
   10 FORMAT ('0*** MODULE GAP_WH_DUMOD5 CALLED')
      WRITE(NOUT, 20) (P(J), J=1,5), Q, R
   20 FORMAT (' PARAMETERS  P=',5(I5,1H,),' Q=',I5,' R=',I5)
      DO I = 1, 3
        SAVE(1, I) = I * 100
        SAVE(2, I) = I * 200
      END DO
      WRITE(NOUT, 30) (SAVE(1,J), SAVE(2,J), J=1,2)
   30 FORMAT (' SAVE DATA:', 4I8)
      WRITE(NOUT, 40)
   40 FORMAT ('0*** MODULE COMPLETED')
      END
