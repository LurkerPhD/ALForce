C gap_if_as_variable.f
C Source: NASTRAN/mis/matdum.f (line 101), matwrt.f (line 61)
C Pattern: "GO TO (10,20,30), IF" where IF is an integer variable,
C          not the Fortran IF keyword. Parser sees IF and expects
C          '(' for IF statement.
C ifort:     OK
C alforce:   FAIL (parse: Expected ( after IF)
      PROGRAM IF_AS_VAR
      INTEGER IF
      IF = 1
C IF is used as a variable in computed GOTO
      GO TO (10,20,30), IF
  10  PRINT *, 'branch 1'
      STOP
  20  PRINT *, 'branch 2'
      STOP
  30  PRINT *, 'branch 3'
      END
