C gap_head_array.f — Source: benchmarks/NASTRAN-95/source/mis/adrprt.f
C ifort:     OK (compile & run)
C alforce:   FAIL (build: COMMON array HEAD shadowed by subroutine HEAD)
C
C Issue: NAME(I) is treated as function/subroutine call instead of
C        array access when NAME is both a COMMON block array AND a
C        subroutine defined in another file.
      PROGRAM GAP_HEAD_ARRAY
      COMMON /OUTPUT/ HEAD(10)
      REAL TSAVE(10)
      DATA HEAD / 1.1, 2.2, 3.3, 4.4, 5.5, 6.6, 7.7, 8.8, 9.9, 10.10 /
      DO 5 I = 1, 10
    5 TSAVE(I) = HEAD(I)
      PRINT *, TSAVE(5)
      END
