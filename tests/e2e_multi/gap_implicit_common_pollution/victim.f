C gap_implicit_common_pollution — implicit scalar vs cross-file COMMON member
C Source: benchmarks/NASTRAN-95/source/mis/adr.f (implicit scalar I)
C
C victim.f uses implicit scalar I as a DO loop index.  It must be typed as a
C scalar INTEGER — NOT as the array I(100) that polluter.f declares in its
C COMMON /PCM/ block.
      SUBROUTINE VICTIM
      J = 0
      DO 10 I = 1, 3
      J = J + I
   10 CONTINUE
      PRINT *, 'J=', J
      RETURN
      END
