C gap_slice_ctor_rank3_mixed — rank>=3 array target with a MIXED section
C (one ranged dim + scalar indices) assigned an array constructor:
C   integer :: c(10,10,10); c(1, 1:5, 2) = (/1,2,3,4,5/)
C _lower_1d_slice_constructor's mixed-section guard evaluated len(tgt.indices)
C against an undefined `tgt` (the HirArrayRef target was never a parameter),
C so any such assignment crashed the pipeline with E030 "name 'tgt' is not
C defined" instead of falling through to the general slice/loop path (audit
C round 9 Finding 1).  The 2-D analog c(1:5,3)=(/.../) lowers fine (row/col
C path), which is why the rank>=3 class was never exercised.
      PROGRAM SLICE_CTOR_R3
      INTEGER C(10,10,10), I
      C = 0
      C(1, 1:5, 2) = (/1, 2, 3, 4, 5/)
      PRINT *, (C(1, I, 2), I = 1, 5)
      END
