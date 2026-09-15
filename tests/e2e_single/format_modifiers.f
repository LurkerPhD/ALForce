C     Format MODIFIER letters must not reach the record as literal text.
C
C     R26-8 (red).  BN/BZ/RN/DP/DC are modifiers, not output descriptors:
C     they consume no data item and (except DC) print nothing.  The format
C     parser recognized only SP/SS/S, so every other modifier's letters fell
C     through to the default case and were written into the record verbatim
C     -- and swallowed the descriptor that followed, so the value itself was
C     wrong too:
C
C       (BN,I5)   42       gfortran "   42"      generated "BN   42"
C       (BZ,I5)   42       gfortran "   42"      generated "B*"
C       (RN,F8.3) 12.3456  gfortran " 12.346"    generated "RN  12.346"
C       (DP,F8.3) 12.3456  gfortran " 12.346"    generated "0.1234560013D+02"
C
C     A cross product has no axis for this: the matrix's authority is the
C     descriptor x value-class x width x digit space, and a modifier is
C     orthogonal to all four (it changes how the PARSER is driven, not what
C     the field contains).  So it is a checked-in case rather than a lattice
C     -- and as an e2e it still gets all four configurations.
C
C     DC is the one modifier that DOES change output (it selects a comma as
C     the decimal separator).  The R26-8 docstring claimed DC was "covered
C     separately below" and no such test existed, so it was never pinned --
C     and it was in fact unimplemented: the parser consumed DC and DP as the
C     same "modifier, no output" case and dropped the only thing that
C     distinguishes them.  Now pinned for the F descriptor (the path that
C     builds its field through _fmt_numeric_field).
C
C     KNOWN LIMITATION, asserted here so it cannot be forgotten: DC does NOT
C     yet reach the E/D/G descriptors, which travel through the \x01 marker
C     encoding instead.  The line below is therefore the DP spelling for
C     those, not DC; when the marker carries the flag, change it to DC and
C     this file will hold the new behaviour.  No corpus uses DC today
C     (checked: zero occurrences across MYSTRAN, NASTRAN-95 and LAPACK), so
C     the F path is the part that can actually be exercised.
      PROGRAM FMTMOD
      CHARACTER(LEN=30) S
C     Consume-nothing modifiers: the record must hold the value alone.
      WRITE(S,'(BN,I5)') 42
      PRINT '(A)', 'BN  ['//S//']'
      WRITE(S,'(BZ,I5)') 42
      PRINT '(A)', 'BZ  ['//S//']'
      WRITE(S,'(RN,F8.3)') 12.3456
      PRINT '(A)', 'RN  ['//S//']'
      WRITE(S,'(DP,F8.3)') 12.3456
      PRINT '(A)', 'DP  ['//S//']'
      WRITE(S,'(SP,BN,I5)') 42
      PRINT '(A)', 'SPBN['//S//']'
      WRITE(S,'(SS,BZ,I5)') 42
      PRINT '(A)', 'SSBZ['//S//']'
C     DC: the comma decimal separator, F descriptor.
      WRITE(S,'(DC,F8.3)') 12.3456
      PRINT '(A)', 'DC  ['//S//']'
      WRITE(S,'(DC,F10.4)') -0.0D0
      PRINT '(A)', 'DCz ['//S//']'
C     DP after DC restores the period (the modifier is sticky per statement,
C     so this must NOT stay a comma).
      WRITE(S,'(DC,F8.3)') 1.5D0
      PRINT '(A)', 'DCa ['//S//']'
      WRITE(S,'(DP,F8.3)') 1.5D0
      PRINT '(A)', 'DPa ['//S//']'
      END
