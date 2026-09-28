C The whole-array accumulator `A = A + B` goes through the eager operator+,
C which materializes the result into a fresh heap array before assigning it
C back over A.  Fortran's own lowering writes into A's storage directly (no
C temporary), so the converted form allocates once per execution where
C gfortran allocates none.
C
C This is the shape MYSTRAN's MITC8_B / EMG family runs once per element per
C integration point (`gg = gg + TRANSPOSE(gg)`, `B = B + B_1(:,:,POINT)*H`),
C measured there as 12.6M extra mallocs over the pure-Fortran build (31.9M
C against 19.3M; 28.4M attributed to the array construction).
C
C Output must be identical either way -- this is a temporary, not a result.
C
C Measured (both -O2): gfortran allocates O(1); the converted form allocates
C once per executed statement.  See tests/perf/whole_array_self_accumulate.f
C for the timing form.
      PROGRAM WHOLE_ARRAY_SELF_ACCUMULATE
      IMPLICIT NONE
      INTEGER ITER, NITER, I, J
      PARAMETER (NITER=200)
      INTEGER, PARAMETER :: N = 8
      REAL*8 A(N,N), B(N,N), S, TOT

      DO I = 1, N
        DO J = 1, N
          A(I,J) = 0.01D0*I + 0.001D0*J
          B(I,J) = 0.02D0*I - 0.003D0*J
        ENDDO
      ENDDO
      S = 0.5D0

      DO ITER = 1, NITER
        A = A + B
        B = B * S
      ENDDO

      TOT = 0.0D0
      DO I = 1, N
        DO J = 1, N
          TOT = TOT + A(I,J) + B(I,J)
        ENDDO
      ENDDO
      PRINT *, 'tot =', TOT
      PRINT *, 'a11 =', A(1,1), ' b88 =', B(N,N)

C     The fused form must still be right when the operand is NOT the same
C     storage pattern -- C is deliberately NON-symmetric, so accumulating
C     TRANSPOSE(C) in place is observable if the walk reads what it wrote.
      DO J = 1, N
        DO I = 1, N
          A(I,J) = 10.0D0*I + J
        ENDDO
      ENDDO
      A = A + TRANSPOSE(A)
      PRINT *, 'a12 =', A(1,2), ' a21 =', A(2,1)
      DO I = 1, N
        PRINT *, (A(I,J), J = 1, N)
      ENDDO

C     And the non-self-accumulating form is untouched (it is a copy).
      A = B
      PRINT *, 'copy a21 =', A(2,1), ' b21 =', B(2,1)

      END
