C gap_slice_read_non1lb_colon — ':' full-range READ on a non-1-lower-bound local
C array: A(0:9,3), SUM(A(:,3)) and A(:5,3).  Round-12 F5: the parser fabricated
C a literal 1 for a bare ':' lower bound (indistinguishable from explicit 1: at
C lowering), so A(:,3) read rows 1..9, silently dropping row 0 (sum 45 → 36 for
C A(I,3)=I; with I*10+3 it was 477 vs 480).  gfortran reads rows 0..9.
      PROGRAM SLICE_NON1LB_COLON
      INTEGER A(0:9, 3), I
      DO I = 0, 9
        A(I,3) = I
      ENDDO
      PRINT *, SUM(A(:,3)), SUM(A(:5,3))
      END
