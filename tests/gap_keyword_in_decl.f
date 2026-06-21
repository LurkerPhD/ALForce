C Pattern: keyword-as-identifier within COMMON/declaration lists.
C Fortran keywords like NO, OR, AND, EQ used as variable names in
C COMMON blocks or LOGICAL declarations confuse the parser.
C Source: NASTRAN-95/mis/cfe1ao.f (NO B in LOGICAL + COMMON)
C ifort: OK (prints: 1 2)
C deepf2c: FAIL (parse)
      PROGRAM GAP_KW_IN_DECL
      LOGICAL NO B, QPR
      COMMON /BLK/ A, NO B, C
      NO B = .TRUE.
      QPR = .TRUE.
      IF (NO B) PRINT *, 'OK'
      END
