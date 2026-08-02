C gap_entry_cross_file — two IF blocks calling ENTRY from another file
C Source: NASTRAN/mis/algpr.f (BUG1 called inside if(debug) blocks)
C
C Pattern: Two separate IF-blocks each call FOO_ENTRY.
C          Inline extern emitted only in first block, scoped to {}.
C          Second block cannot see it → compile error.
C
C ifort: OK / deepf2c: FAIL (foo_entry_ not declared in 2nd IF block)
      SUBROUTINE GAP_ENTRY_CALL(DEBUG)
      LOGICAL DEBUG
      IF (DEBUG) THEN
          CALL FOO_ENTRY(1.0, 2.0, 3.0)
      END IF
      IF (DEBUG) THEN
          CALL FOO_ENTRY(4.0, 5.0, 6.0)
      END IF
      RETURN
      END
