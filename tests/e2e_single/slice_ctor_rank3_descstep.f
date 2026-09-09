C gap_slice_ctor_rank3_descstep — rank>=3 array-constructor slice write with
C a DESCENDING (negative) step on the ranged dim:
C   INTEGER C(10,10,10);  C(1, 9:1:-2, 2) = (/1,2,3,4,5/)
C Round-11 C-2: round-10's step threading reached the runtime walker, which
C only rolled ASCENDING — lo=9>hi=1 was treated as an empty section and the
C write silently no-op'd (all zeros).  Pre-round-10 it crashed loudly (E030);
C post-round-10 it silently miscompiled.  gfortran prints 5 0 4 0 3 0 2 0 1
C (descending positions 9,7,5,3,1 receive ctor elements 1,2,3,4,5 in walk
C order).
      PROGRAM SLICE_CTOR_R3DESC
      INTEGER C(10,10,10), I
      C = 0
      C(1, 9:1:-2, 2) = (/1, 2, 3, 4, 5/)
      PRINT *, (C(1, I, 2), I = 1, 9)
      END
