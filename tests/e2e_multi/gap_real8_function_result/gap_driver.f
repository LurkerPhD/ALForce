C gap_real8_function_result - Fortran driver (NOT converted to C++).
C Calls the converted C++ GAP_REAL8_FUNC and prints the result; the
C output is compared against the pure-Fortran reference.
      PROGRAM GAP_DRIVER
      IMPLICIT NONE
      REAL(8) :: R, S, T, D
      REAL(8), EXTERNAL :: GAP_REAL8_FUNC
      R = 1.5D0
      S = 2.5D0
      T = 3.5D0
      D = GAP_REAL8_FUNC( R, S, T )
      WRITE(*,'(A,F30.18)') 'D=', D
      IF ( ABS(D - 13.248456789123456789D0) .LT. 1.0D-10 ) THEN
        WRITE(*,'(A)') 'PASS'
      ELSE
        WRITE(*,'(A)') 'FAIL'
      END IF
      END
