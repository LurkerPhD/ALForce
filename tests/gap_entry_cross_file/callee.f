C gap_entry_cross_file — ENTRY point cross-file reference broken
C Source: NASTRAN/mis/amgb1.f (CALL BUG1), algpr.f (BUG1 in if-debug)
C
C Pattern: File A defines SUBROUTINE FOO with ENTRY FOO_ENTRY.
C          File B calls FOO_ENTRY inside IF(DEBUG) blocks.
C          Generator tracks FOO in func_def_file but NOT FOO_ENTRY,
C          so cross-file #include "callee.h" never emitted.
C          Instead, inline extern emitted inside first IF block,
C          scoped to {} — second IF block can't see it.
C
C Correct: emit #include "callee.h" (not inline extern inside braces).
C ifort: OK / deepf2c: FAIL (foo_entry_ not declared in 2nd IF block)
      SUBROUTINE FOO(A, B, C)
      REAL A, B, C
      PRINT *, 'FOO:', A, B, C
      RETURN
      ENTRY FOO_ENTRY(A, B, C)
      PRINT *, 'FOO_ENTRY:', A, B, C
      RETURN
      END
