C gap_slice_whole_array_rhs — rank>=2 section write with a WHOLE-ARRAY RHS:
C X(1:5,1:5) = A.  Round-12 F6: the generic section loop assigned the whole
C f2c::arr object to each element (x[flat] = a) → CPP_BUILD_FAIL.  gfortran
C does an element-wise section-to-section copy.
      PROGRAM SLICE_WHOLE_RHS
      INTEGER X(5,5), A(5,5), I, J
      DO J = 1, 5
        DO I = 1, 5
          A(I,J) = I*10 + J
        ENDDO
      ENDDO
      X(1:5, 1:5) = A
      PRINT *, X(3,4), X(1,1), X(5,5)
      END
