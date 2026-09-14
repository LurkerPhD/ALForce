C gap_slice_multidim_desc_write — DESCENDING multi-dim section write:
C B(9:1:-2, 5:1:-2) = 9.  Round-13 R13-D1: _nest_slice_loops always emitted
C '<=', so a descending multi-dim write generated for(lv=9; lv<=1; lv+=-2)
C — zero iterations, silent all-zeros (the 1-D analog was fixed in round-12
C F3 but the multi-dim loop path never became direction-aware).
      PROGRAM SLICE_MULTIDIM_DESC
      INTEGER B(9,5)
      B = 0
      B(9:1:-2, 5:1:-2) = 9
      WRITE(*,*) B(9,5), B(5,3), B(3,5), B(1,1)
      END
