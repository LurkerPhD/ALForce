C gap_wh_phdmia_2.f — Source: benchmarks/NASTRAN-95/source/mis/phdmia.f
C Prod cycle: phdmia  Failure: BUILD_FAIL
C
C Root cause: local variable 'kp' (assigned from COMMON /PHDMIX/ KPP) is
C not declared in ENTRY function bodies because it is only referenced via
C computed GOTO (GO TO (lbl1, lbl2), kp) in shared trailing code, and
C _collect_stmt_names in generator.py does not extract variable names from
C ComputedGoto nodes. nkp (=8/kp) IS declared in ENTRY functions because
C the prior Assignment "NKP = 8/KP" triggers collection of KP; but when
C kp itself only appears in the computed GOTO in the entry's shared body,
C it gets missed.
C
C Fortran:   OK (compile & run)
C deepf2c:   BUILD_FAIL — 'LOCAL' was not declared in ENTRY BAR function scope
      PROGRAM GAP_WH_PHDMIA_2
      COMMON /CTRL/ VAL
      VAL = 1
      CALL FOO
      CALL BAR
      PRINT *, 'PASS'
      END

      SUBROUTINE FOO
      COMMON /CTRL/ VAL
      LOCAL = VAL
      GO TO (10, 20), LOCAL
   10 PRINT *, 'LOCAL=1'
      GO TO 500
   20 PRINT *, 'LOCAL=2'
      GO TO 500

      ENTRY BAR
      GO TO 500

  500 GO TO (100, 200), LOCAL
  100 PRINT *, 'ENTRY LOCAL=1'
      RETURN
  200 PRINT *, 'ENTRY LOCAL=2'
      RETURN
      END
