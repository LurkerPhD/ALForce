C     Test: ADRI-like loop with COMMON and array access
C     Extracted from: benchmarks/NASTRAN-95/source/mis/adri.f
C
C     Bug: When adri.f is converted to C++, the NASTRAN output phase
C     (COND module) enters an infinite loop.  Root cause is suspected
C     memory corruption from generated C++ array/COMMON handling.
C
C     This minimal test exercises COMMON block access, array indexing
C     via passed 1-element array (used as variable-length), and loops
C     that closely mirror adri's structure.
C
      SUBROUTINE ADRI_LIKE (FL,NFREQ,NCOL,BOV)
      REAL FL(*)
      COMMON /BLANK / BOV2, X
      INTEGER NFREQ, NCOL
      REAL TWOPI
      PARAMETER (TWOPI = 6.283185)
C
      IPI = 5
      NL = 2*NFREQ
      N = NFREQ + 1
C
      DO 10 I = 1, NFREQ
        FL(NL) = FL(N-I)*TWOPI*BOV
        FL(NL-1) = 0.0
        NL = NL - 2
 10   CONTINUE
C
      RMI = 1.E20
      RMS = 0.0
      DO 30 I = 1, 10, 2
        RMX = ABS(FL(IPI+I-1) - X)
        RMI = AMIN1(RMI, RMX)
        IF (RMX .GT. RMI) GOTO 30
        RMS = FL(IPI+I-1)
 30   CONTINUE
C
      WRITE(6,*) 'RMI=', RMI, ' RMS=', RMS
      RETURN
      END

      PROGRAM TEST_ADRI
      REAL FL(100)
      COMMON /BLANK / BOV2, X
C
      X = 1.5
      BOV2 = 2.0
      FL(1) = 1.0
      FL(2) = 2.0
      FL(3) = 3.0
      FL(4) = 4.0
C
      CALL ADRI_LIKE (FL, 4, 2, 1.0)
      WRITE(6,*) 'FL(1)=', FL(1), ' FL(2)=', FL(2),
     $   ' FL(3)=', FL(3), ' FL(4)=', FL(4)
      END
