C gap_single_range_array_rhs — a section with exactly ONE ranged dimension
C taking an ARRAY rhs: A(2:4,5) = C(1:3).
C
C Fortran (gfortran -O2 0 errors; SIZE(C(1:N)) must equal 3 or it is a
C COMPILE error — "Different shape for array assignment (3 and 2)"):
C   A(2:4,5) = C(1:3)  →  A(2,5)=7  A(3,5)=14  A(4,5)=21, rest 0
C
C alforce (before this test): emitted
C     a.col(5, f2c::range{2,4}) = c({1,3});
C which does NOT compile — row_proxy has no operator=, only slice_proxy
C does (src/runtime/array_v2.h).  The single-range path therefore has no
C working array-rhs route today.
      PROGRAM SINGLE_RANGE_ARR_RHS
      INTEGER A(4,5), C(4), I, J
      DO I = 1, 4
        C(I) = I * 7
      ENDDO
      DO J = 1, 5
        DO I = 1, 4
          A(I,J) = 0
        ENDDO
      ENDDO

      A(2:4,5) = C(1:3)
      WRITE(*,*) ((A(I,J), I = 1, 4), J = 1, 5)
      END
