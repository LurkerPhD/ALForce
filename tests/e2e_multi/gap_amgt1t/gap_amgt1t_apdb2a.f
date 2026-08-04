C gap_amgt1t_apdb2a.f — Source: benchmarks/NASTRAN-95/source/mis/apdb2a.f
C Alphabetically-last unit that ALSO declares a local array F1(3).
C Its presence makes the merged flat symbol view (used by SaveParamPass
C under -fno-automatic) resolve F1 to THIS unit's symbol, so the F1 in
C gap_amgt1t_amgt1t.f is not hoisted to file scope.  Without this file
C (2-file case) the bug does not reproduce.
      SUBROUTINE APDB2A (NSTNS)
      INTEGER NSTNS
      DIMENSION F1(3),S1(3)
      DO 12 I = 1,3
      S1(I) = I
 12   F1(I) = S1(I)
      PRINT *, 'APDB2A-F1=', F1(1), F1(2), F1(3)
      RETURN
      END
