C gap_wh_xsem00.f — Source: benchmarks/NASTRAN-95/source/mis/xsem00.f
C Prod cycle: xsem00  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C Root cause: COMMON block array variables declared across multiple
C continuation lines with mixed line-type indicators (1, F, G, H)
C are not correctly parsed by the fixed-format preprocessor.  The
C multi-line COMMON pattern splits /XFIST/ and /OSCENT/ across
C continuation cards, causing the parser to miss the COMMON
C declaration entirely.  Variables like FIST(2) / INOSCR(200) are
C then emitted as scalar locals instead of COMMON array references.
C
      PROGRAM GAP_WH_XSEM00
      COMMON /XFIST/ FIST(2)
     1
     F      /OSCENT/ INOSCR(200)
      FIST(1) = 1
      INOSCR(6) = 1
      IF (FIST(1).EQ.1 .AND. INOSCR(6).EQ.1) PRINT *, 'PASS'
      IF (FIST(1).NE.1 .OR. INOSCR(6).NE.1) PRINT *, 'FAIL'
      END
