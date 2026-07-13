C gap_wh_allmat.f - Minimal test for shared-label DO loops (56 used for both
C   outer and inner) where code after the shared terminal statement must be
C   outside the outer loop, not nested inside it.
C
C Extracted from: benchmarks/NASTRAN-95/source/mis/allmat.f
C Original: DO 56 L=1,NCAL / DO 56 I=1,N with shared terminal 56 A(I,L)=VECT(I),
C   followed by DO 61 J=1,NCAL normalization. deepf2c generates DO 61 inside
C   DO 56 L, corrupting loop variable L when DO 61 body reassigns L.
C
C ifort:     OK (compile & run)
C deepf2c:   DIFF (wrong output - nested DO 61 inside DO 56)
C
      PROGRAM GAP_WH_ALLMAT
      INTEGER N, NCAL
      PARAMETER (N=4, NCAL=N)
      COMPLEX A(N,N), VECT(N)
      INTEGER I, J, L

C     Set up a simple test: identity matrix scaled
      DO 10 I = 1, N
         DO 10 J = 1, N
            A(I,J) = 0.0
            IF (I .EQ. J) A(I,J) = (1.0, 0.0)
   10 CONTINUE

C     Fill VECT with test values
      DO 20 I = 1, N
         VECT(I) = CMPLX(REAL(I), 0.0)
   20 CONTINUE

C     This shared-label pattern is the crux of the bug
      DO 56 L = 1, NCAL
         DO 56 I = 1, N
   56    A(I, L) = VECT(I)

C     If deepf2c nests this inside DO 56 L, L gets corrupted
C     by the "L = J" below, causing wrong output
      DO 61 J = 1, NCAL
         L = J
         PRINT *, "EIGENVECTOR", J, "IS", L
   61 CONTINUE

C     Print final matrix to verify A is filled correctly
      PRINT *, "MATRIX A:"
      DO 30 I = 1, N
         PRINT 100, (A(I,J), J = 1, N)
   30 CONTINUE
  100 FORMAT(4(1X,F5.1,SP,F5.1,"i"))

C     Verify: A should be identity matrix
      DO 40 I = 1, N
         IF (CABS(A(I,I) - CMPLX(1.0, 0.0)) .GT. 1.0E-6) THEN
            PRINT *, "FAIL: A(", I, ",", I, ") = ", A(I,I)
            GOTO 99
         END IF
   40 CONTINUE
      PRINT *, "PASS"
   99 END
