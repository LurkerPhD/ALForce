C The sibling of param_type_implicit_data.f for an explicit IMPLICIT
C statement: PARAMETER P has no expression use site (only the DATA
C statement names it), so its type must come from the unit's own
C ``IMPLICIT REAL*8 (A-H,O-Z)`` rule — not from a hardcoded INTEGER
C fallback, and not silently demoted to the default REAL*4 width.
      PROGRAM PDATD8
      IMPLICIT REAL*8 (A-H,O-Z)
      REAL*8 R
      PARAMETER (P=2.5D0)
      DATA R /P/
      IF (R .GT. 2.0D0) THEN
      PRINT *, 'GREATER'
      ELSE
      PRINT *, 'NOTGREATER'
      END IF
      END
