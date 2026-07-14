C gap_wh_phdmia.f — Source: benchmarks/NASTRAN-95/source/mis/phdmia.f
C Prod cycle: phdmia  Failure: BUILD_FAIL
C deepf2c generates switch(label) with case values referencing labels
C that don't exist in some ENTRY function bodies (assigned GO TO).
C Fortran:   OK
C deepf2c:   BUILD_FAIL — label_100/label_300 used but not defined
C
C Root cause: ASSIGN + computed GO TO across ENTRY points.
C ENTRY FOO uses labels 100 and 300, but ENTRY BAR only uses 500.
C The shared computed GO TO at 200 references all labels, but deepf2c
C generates the switch with all cases even in BAR's body where 100/300
C don't exist.
      PROGRAM GAP_WH_PHDMIA
      INTEGER RET
      LOGICAL FIRST
      DATA FIRST /.TRUE./
C
C Call FOO entry first (uses label 100)
      CALL FOO
      FIRST = .FALSE.
C
C Call BAR entry (uses label 500) — should not crash
      CALL BAR
      PRINT *, 'PASS'
      END
C
      SUBROUTINE FOO
      INTEGER RET
      COMMON /DATA/ X
C
      ASSIGN 100 TO RET
      GO TO 200
  100 X = 42.0
      PRINT *, 'FOO:X=', X
      RETURN
C
      ENTRY BAR
      ASSIGN 500 TO RET
      GO TO 200
  500 X = -1.0
      RETURN
C
  200 GO TO RET, (100, 500)
      END
