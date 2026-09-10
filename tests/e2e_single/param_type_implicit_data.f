C A PARAMETER's type is a property of the DECLARATION, fixed by an
C explicit type declaration or the unit's IMPLICIT rules — never by
C whichever statement happens to reference the name.  Here P is used only
C by a DATA statement (never in an expression), so the implicit-typing
C resolver has no use site to work from; the emitted definition must still
C label P REAL (first letter not I-N -> REAL under the F77 default rules).
C A hardcoded INTEGER fallback defines P as an integer holding 2, so the
C DATA-initialized R compares as not-greater-than 2.0 and the branch taken
C is visibly the wrong one (a bare numeric print would be silently
C swallowed by the diff runner's numeric tolerance).
      PROGRAM PDATI
      REAL R
      PARAMETER (P=2.5)
      DATA R /P/
      IF (R .GT. 2.0) THEN
      PRINT *, 'GREATER'
      ELSE
      PRINT *, 'NOTGREATER'
      END IF
      END
