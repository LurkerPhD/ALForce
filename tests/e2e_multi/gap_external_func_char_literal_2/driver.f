C gap_external_func_char_literal_2 — test driver (Fortran only, not converted)
      PROGRAM GAP_EFCL_DRV
      REAL*8 :: X
      CALL GAP_CALL_SUB(X)
      PRINT *, 'GAP OK: X=', X
      END
