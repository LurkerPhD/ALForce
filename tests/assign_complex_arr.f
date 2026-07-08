      PROGRAM TEST_COMPLEX_ASSIGN
C
C     Minimal test for complex-to-complex array assignment.
C     Tests whether deepf2c preserves imaginary parts when assigning
C     a complex expression to a complex array element indexed by a
C     variable (non-constant index).
C
C     Pattern from allmat.f lines 32-37:
C       COMPLEX LAMBDA(2), TEMP, SHIFT(1)
C       LAMBDA(M) = TEMP + SHIFT(1)
C
C     If C++ code uses .r on the RHS, the imaginary part is lost.
C
      COMPLEX LAMBDA(2), TEMP, SHIFT_VAL
      INTEGER M
C
      M = 2
      SHIFT_VAL = (1.0, 2.0)
      TEMP = (3.0, 4.0)
C
C     This is the critical assignment pattern:
C     complex array element at variable index = complex expression
C
      LAMBDA(M) = TEMP + SHIFT_VAL
C
C     Expected: (4.0, 6.0)
C     If .r bug: (4.0, 0.0) — imaginary part lost!
C
      WRITE (*, '(A,2F8.4)') 'LAMBDA(M) = ', LAMBDA(M)
C
C     Also test direct element access (constant index)
C
      LAMBDA(1) = TEMP + SHIFT_VAL
      WRITE (*, '(A,2F8.4)') 'LAMBDA(1) = ', LAMBDA(1)
C
C     Test: M-1 as index expression
C
      LAMBDA(M-1) = TEMP - SHIFT_VAL
      WRITE (*, '(A,2F8.4)') 'LAMBDA(M-1) = ', LAMBDA(M-1)
C
C     Verify: if imaginary part is zero, the test FAILS
C
      IF (AIMAG(LAMBDA(M)) .EQ. 0.0) THEN
          WRITE (*, '(A)') 'FAIL: imaginary part lost!'
      ELSE
          WRITE (*, '(A)') 'PASS: imaginary part preserved'
      END IF
C
      END
