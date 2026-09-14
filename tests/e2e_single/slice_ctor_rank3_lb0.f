C gap_slice_ctor_rank3_lb0 — rank>=3 mixed-section array-constructor write on
C a NON-1-LOWER-BOUND local:  C(0:9,0:9,0:9), C(1, 1:5, 2) = (/1,2,3,4,5/).
C Round-9 F1 gated the raw-write path on extent strings being plain digit
C literals, so the constant extent '(9)-(0)+1' failed and the write fell to
C the generic loop, which assigned the WHOLE constructor list to each element
C (CPP_BUILD_FAIL) (audit round 10 F1-B).  gfortran prints 1 2 3 4 5.
      PROGRAM SLICE_CTOR_R3LB
      INTEGER C(0:9, 0:9, 0:9), I
      C = 0
      C(1, 1:5, 2) = (/1, 2, 3, 4, 5/)
      PRINT *, (C(1, I, 2), I = 1, 5)
      END
