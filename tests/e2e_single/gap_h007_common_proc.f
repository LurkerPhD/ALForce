C gap_h007_common_proc — H007 gate false positive: a FUNCTION whose name is
C also a COMMON /BLK1/ member in another program unit.
C
C Source: NASTRAN-95 mis/ai.f (FUNCTION AI) + mis/akapm.f etc.
C (COMMON /BLK1/ ... AI ...).  _register_common_global in-place marks the
C global FUNCTION symbol is_common=True, and ScopedSymbolTable.lookup
C excludes COMMON members from global fallback -> the FUNCTION's own result
C assignment `AI = X` fails H007 name resolution -> convert fails.
C
C Fortran:   PASS (prints 3.00000000)
C alforce:   FAIL (H007: unit 'AI' references variable 'ai' -> no .cpp)
      FUNCTION AI (X)
      AI = X
      END
      SUBROUTINE B
      COMMON /BLK1/ SCRK, AI
      AI = 2.0
      END
      PROGRAM GAP_H007_COMMON_PROC
      PRINT *, AI(3.0)
      END
