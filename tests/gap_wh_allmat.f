C gap_wh_allmat.f - Minimal test for shared-label DO loops with a label
C   before the inner DO that shares the same label as the outer DO.
C   Code after the shared terminal statement must be outside the outer loop,
C   but deepf2c incorrectly nests it inside, corrupting the loop variable.
C
C Extracted from: benchmarks/NASTRAN-95/source/mis/allmat.f
C Original: DO 56 L=1,NCAL ... label_55 DO 56 I=1,N / 56 A(I,L)=VECT(I),
C   followed by DO 61 J=1,NCAL normalization. deepf2c generates DO 61 inside
C   DO 56 L, corrupting loop variable L when DO 61 body reassigns L.
C
C ifort:     OK (compile and run)
C deepf2c:   DIFF (nested DO 61 inside DO 56 - output mismatch)
C
      PROGRAM GAP_WH_ALLMAT
      COMPLEX A(4,4), VECT(4)
      INTEGER I, J, L

C     Initialize: identity matrix
      DO 10 I = 1, 4
         DO 10 J = 1, 4
            A(I,J) = (0.0, 0.0)
            IF (I .EQ. J) A(I,J) = (1.0, 0.0)
   10 CONTINUE

C     Set up vector values
      DO 20 I = 1, 4
         VECT(I) = CMPLX(REAL(I), 0.0)
   20 CONTINUE

C     Shared-label DO loop (label 55 before inner DO 56):
C     This is the exact pattern from allmat.f that causes deepf2c
C     to misplace subsequent code inside the outer loop.
      DO 56 L = 1, 4
         GOTO 55
   55    DO 56 I = 1, 4
   56    A(I, L) = VECT(I)

C     This loop must be OUTSIDE the DO 56 loop. If deepf2c nests it
C     inside, then when it reassigns L below, the outer DO 56 L
C     loop variable gets corrupted, producing wrong iteration count.
      DO 61 J = 1, 4
         L = J
         PRINT *, "EIGENVECTOR", J, "IS", L
   61 CONTINUE

C     Verify: A(I,I) should equal I (since VECT(I) = (I, 0))
      DO 30 I = 1, 4
         IF (CABS(A(I,I) - CMPLX(REAL(I), 0.0)) .GT. 1.0E-6) THEN
            PRINT *, "FAIL: A(", I, ",", I, ") = ", A(I,I), " EXPECTED ", I
            GOTO 99
         END IF
   30 CONTINUE
      PRINT *, "PASS"
   99 END
