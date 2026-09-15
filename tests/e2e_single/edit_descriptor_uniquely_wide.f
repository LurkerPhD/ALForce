C     Edit-descriptor cases at (w,d) combinations the generated format
C     matrix does not lattice over.
C
C     The matrix's cross product is the authority for the descriptor x
C     value-class x width x digit space, but a lattice cannot be dense: its
C     WIDTHS_REAL/DIGITS are chosen so the BEHAVIOUR boundaries are reachable
C     (narrow widths for the overflow ladder, d=5 for the kP carry), not so
C     that every (w,d) a regression was reported at is a lattice point.
C     These five are the (w,d) points from the retired E/D unit tests that
C     are NOT any matrix cell -- measured by comparing each case's
C     (format, output-shape) signature against all 20114 matrix cells, which
C     left exactly these five uncovered:
C
C       (D20.8)  0.012345D0          -> "      0.12345000D-01"
C       (E18.9)  0.012345D0          -> "   0.123450000E-01"
C       (E13.1)  1234.5D0            -> "      0.1E+04"
C       (E17.2)  1234.5D0            -> "         0.12E+04"
C       (E25.15) 2.718281828459045D0 -> "    0.271828182845905E+01"
C
C     Widening the lattice instead would have cost ~38000 cells for three
C     widths and three digit counts -- a hand-written case's exact
C     parameters are not a behaviour dimension, so they belong here, one
C     checked-in file that still gets all four configurations.
      PROGRAM EDGEWD
      CHARACTER(LEN=60) S
      WRITE(S,'(D20.8)') 0.012345D0
      PRINT '(A)', 'D20.8   ['//S//']'
      WRITE(S,'(E18.9)') 0.012345D0
      PRINT '(A)', 'E18.9   ['//S//']'
      WRITE(S,'(E13.1)') 1234.5D0
      PRINT '(A)', 'E13.1   ['//S//']'
      WRITE(S,'(E17.2)') 1234.5D0
      PRINT '(A)', 'E17.2   ['//S//']'
      WRITE(S,'(E25.15)') 2.718281828459045D0
      PRINT '(A)', 'E25.15  ['//S//']'
      END
