C gap_open_char_array.f — Source: benchmarks/NASTRAN-95/source/mis/dumod5.f
C Extracted from: dumod5.f lines 115-159
C Feature: OPEN statement with FILE=char_array(subscript) where char array
C          is in COMMON. alforce passes the whole array instead of subscripting.
C ifort:     OK (compile & run)
C alforce:   FAIL (BUILD_FAIL — no matching function call for .file())
      PROGRAM GAP_OPEN_CHAR_ARRAY
      CHARACTER*80 DSNAMES(89)
      COMMON /DSNAME/ DSNAMES
      INTEGER TAPE
      DATA TAPE /15/
      DSNAMES(TAPE) = '/tmp/test_output'
      OPEN(UNIT=TAPE, FILE=DSNAMES(TAPE), FORM='UNFORMATTED',
     1     STATUS='UNKNOWN')
      CLOSE(TAPE)
      PRINT *, 'OK: opened and closed unit', TAPE
      END
