      PROGRAM P
C     An array dummy whose type is declared separately from its
C     DIMENSION, forwarded to another procedure.
C     The explicit type statement (INTEGER B) makes the argument pass as
C     '&b' -- the Fortran by-reference spelling -- while the DIMENSION
C     makes the declaration an array view.  '&' on a Fortran array object
C     must be its first element's address; if it is the VIEW OBJECT's
C     address instead, the callee writes into the view's own pointer
C     member and the caller reads back untouched storage.
C     NASTRAN's BANDIT chain died on exactly this (SIGSEGV, 5 of 132).
      INTEGER N
      PARAMETER (N=6)
      INTEGER A
      DIMENSION A(N)
      INTEGER I
      DO 10 I = 1, N
        A(I) = 0
   10 CONTINUE
      CALL MID (A, N)
      DO 20 I = 1, N
        WRITE (*, '(I2,1H[,I4,1H])') I, A(I)
   20 CONTINUE
      END

      SUBROUTINE MID (B, N)
      INTEGER N
      INTEGER B
      DIMENSION B(6)
      CALL FILL (B, N)
      CALL BUMP (B, N)
      END

      SUBROUTINE FILL (C, N)
      INTEGER N, I
      INTEGER C
      DIMENSION C(6)
      DO 10 I = 1, N
        C(I) = I * 11
   10 CONTINUE
      END

      SUBROUTINE BUMP (C, N)
      INTEGER N, I, J
      INTEGER C
      DIMENSION C(6)
      DO 10 I = 1, N
        J = C(I)
        C(I) = J + 1
   10 CONTINUE
      END
