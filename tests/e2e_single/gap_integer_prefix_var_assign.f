C gap_integer_prefix_var_assign.f -- source: benchmarks/MYSTRAN/Source/LK1/L1A-BD/BD_TEMPRP.f90
C production cycle: BD_TEMPRP   failure: BUILD_FAIL
C
C Root cause: identifiers whose name starts with a Fortran type keyword
C are split by the lexer -- INTEGERS is tokenized as INTEGER + S.  The
C assignment statement
C     INTEGERS = 'N'
C is therefore mis-parsed as a declaration "INTEGER S = 'N'" (confirmed in
C parse.json: Declaration{var_type: INTEGER, name: "S", initial_value: 'N'}),
C and lowering emits
C     static f2c_integer s = "N";
C at file scope -- invalid conversion from const char* to f2c_integer
C (aka int), a C++ BUILD_FAIL identical to the BD_TEMPRP cycle.
      PROGRAM GAP_INTEGER_PREFIX_VAR_ASSIGN
      IMPLICIT NONE
      CHARACTER(1) :: INTEGERS = 'X'
      INTEGERS = 'N'
      IF (INTEGERS == 'N') THEN
         PRINT *, 'RESULT: N'
      ELSE
         PRINT *, 'RESULT: OTHER'
      ENDIF
      END PROGRAM GAP_INTEGER_PREFIX_VAR_ASSIGN
