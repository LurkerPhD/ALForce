C Pattern: 'NO' used as LOGICAL variable name via spaced identifier.
C Without LOGICAL declaration, NO B works as COMMON member.
C With LOGICAL, the type+keyword interaction breaks parsing.
C ifort: OK (prints: T)
C alforce: FAIL
      PROGRAM GAP_KW_LOGICAL
      LOGICAL NO B
      NO B = .TRUE.
      IF (NO B) PRINT *, 'T'
      END
