C gap_alg18.f — source: benchmarks/NASTRAN-95/source/mis/alg18.f
C production cycle: mis/alg18   failure: CRASHED T16-01-1A
C
C Root cause: fixed-form continuation splits a dummy-argument name
C across the line break.  In the SUBROUTINE statement the identifier
C RDIUS is cut as "RDI" at end of line 1 and continued as "US" on
C line 2.  alforce lexes the continuation as separate tokens and emits
C TWO dummy arguments (RDI, US) instead of one (RDIUS): the generated
C C++ signature has 16 parameters while callers pass 15.  Every
C argument after Y2 shifts by one slot — the caller's S (array) lands
C on the dummy US (unused) and the caller's C1 (REAL scalar) lands on
C the dummy S (treated as an array pointer), while C1 reads past the
C argument list.  The mixed NASTRAN binary crashes with SIGSEGV on
C benchmark T16-01-1A (1.2s).
C
C Original pattern (alg18.f lines 1-2):
C      SUBROUTINE ALG18 (BETA1,BETA2,I1,I2,FACT,X0,Y0,S0,XR,Y1,X1,Y2,RDI
C     1US,S,C1)
C
      PROGRAM GAP_ALG18
      DIMENSION S(80)
      BETA1 = 0.5
      BETA2 = 1.2
      I1 = 1
      I2 = 5
      FACT = 1.0
      X0 = 0.0
      Y0 = 0.0
      S0 = 0.0
      XR = 10.0
      C1 = 3.0
      CALL ALG18 (BETA1,BETA2,I1,I2,FACT,X0,Y0,S0,XR,Y1,X1,Y2,
     1            RDIUS,S,C1)
      PRINT *, 'GAP_ALG18 S2=', S(2), ' S5=', S(5)
      PRINT *, 'GAP_ALG18 OK'
      END
C
      SUBROUTINE ALG18 (BETA1,BETA2,I1,I2,FACT,X0,Y0,S0,XR,Y1,X1,Y2,RDI
     1US,S,C1)
      DIMENSION S(80)
      DELX=XR/FLOAT(I2-I1)
      XX=X0
      I3=I1+1
      IF (BETA1.EQ.BETA2) GO TO 20
      Y1=-COS(BETA1/C1)/(SIN(BETA1/C1)-SIN(BETA2/C1))
      X1=SIN(BETA1/C1)/(SIN(BETA1/C1)-SIN(BETA2/C1))
      Y2=TAN((BETA1+BETA2)/(2.0*C1))
      RDIUS=ABS(1.0/(SIN(BETA1/C1)-SIN(BETA2/C1)))
      Y2=Y2*FACT+Y0
      Y1=Y1*FACT+Y0
      X1=X1*FACT+X0
      RDIUS=RDIUS*FACT
      DO 10 J=I3,I2
      XX=XX+DELX
      PHI1=ATAN(-1./SQRT(RDIUS**2-(XX-X1)**2)*(XX-X1))
      IF ((BETA1-BETA2).LT.0.0) PHI1=-PHI1
      PHI2=ABS(BETA1/C1-PHI1)
10    S(J)=RDIUS*PHI2+S0
      RETURN
20    AM=TAN(BETA1/C1)
      DO 30 J=I3,I2
      XX=XX+DELX
30    S(J)=(XX-X0)*SQRT(AM*AM+1.0)+S0
      Y2=AM*(XX-X0)+Y0
      RETURN
      END
