C gap_slice_1d_stepvar_write - 1-D section write with a RUNTIME-negative step
C expression (B=-2): round-12/13 lowering classifies direction by str(step).
C startswith("-"), which misses a variable step -> emits <= loop that
C silently no-ops (all zeros) instead of writing 9,7,5,3,1.
C Root cause #2 (Change 3): structural direction, not rendered-text sign.

      PROGRAM P
      INTEGER A(9), B, I
      A = 0
      B = -2
      A(9:1:B) = 7
      WRITE(*,*) A
      END
