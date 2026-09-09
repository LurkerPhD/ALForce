C gap_slice_section_to_section_offset — whole-array RHS copied into a section
C whose lower bound != 1: X(2:4,2:4) = A on A(3,3).  Round-13 R13-D3:
C round-12 F6's rewrite copied the LHS absolute ranges onto the RHS, so A was
C read at indices 2..4 of its 3-element extent (OOB).  The RHS must be indexed
C relative to the section (lv - lhs_lo + rhs_lb).
      PROGRAM SLICE_SEC2SEC_OFFSET
      INTEGER X(5,5), A(3,3), I, J
      X = 0
      DO J = 1, 3
        DO I = 1, 3
          A(I,J) = I*10 + J
        ENDDO
      ENDDO
      X(2:4, 2:4) = A
      PRINT *, X(2,2), X(3,3), X(4,4), X(2,4)
      END
