C gap_space_in_arg_name.f — fixed-form spaced identifier used as a dummy
C argument.  "A OR B" == "AORB" (Fortran ignores blanks inside names), and
C the subroutine receives the value 2 through it.  alforce splits "A OR B"
C in the argument list into two spurious REAL parameters (sor/f) and leaves
C the INTEGER symbol referenced in the body uninitialized, so the incoming
C value is dropped and the branch never fires.
C
C Source: benchmarks/NASTRAN-95/source/mis/strscn.f  (SUBROUTINE STRSCN (S OR F))
C Prod cycle: mis/strscn  Failure: DIFF (D01-03-4A)
C Fortran:  PASS (prints PASS VALUE=2)
C alforce:  DIFF (prints VALUE NOT MATCHED)
      SUBROUTINE SUB (A OR B)
      INTEGER A OR B
      IF (AORB .EQ. 2) THEN
         WRITE(6,*) 'PASS VALUE=2'
      ELSE
         WRITE(6,*) 'VALUE NOT MATCHED'
      ENDIF
      RETURN
      END
      PROGRAM GAP_SPACE_ARG
      CALL SUB (2)
      END
