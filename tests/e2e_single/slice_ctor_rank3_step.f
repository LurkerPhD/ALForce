C gap_slice_ctor_rank3_step — rank>=3 mixed-section array-constructor write
C WITH a stepped ranged dim:  c(1, 1:9:2, 2) = (/1,2,3,4,5/) on C(10,10,10).
C Round-9 F1's raw-write path destructured the range as [lo,hi] and crashed
C E030 'too many values to unpack' on the 3-element [lo,hi,step] (audit round
C 10 F1-A).  gfortran prints 1 0 2 0 3 0 4 0 5 (odd positions filled, evens 0).
      PROGRAM SLICE_CTOR_R3S
      INTEGER C(10,10,10), I
      C = 0
      C(1, 1:9:2, 2) = (/1, 2, 3, 4, 5/)
      PRINT *, (C(1, I, 2), I = 1, 9)
      END
