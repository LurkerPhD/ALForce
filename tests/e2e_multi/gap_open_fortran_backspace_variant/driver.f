C gap_open_fortran_backspace_variant — discriminating variant of
C gap_open_fortran_backspace: NO BACKSPACE statement.  The converted
C C++ routine OPENs unit 8 and READs one line (C++ side); the
C native-Fortran driver then continues with three interleaved READS.
C
C Pure-Fortran run:  READ_ONE consumes line 1, the three driver READS
C   get lines 2/3/4 → stdout: LINE2 / LINE3 / LINE4.
C Mixed run:         a proxy fix that only makes BACKSPACE pull the
C   Fortran runtime position (but leaves the converted READ position
C   unpublished) keeps the runtime at the OPEN-time offset, so the
C   first Fortran READ re-reads LINE 1 → stdout: LINE1 / LINE2 / LINE3
C   (DIFF).  The authority fix publishes the C++ read position after
C   every converted READ, so the Fortran READS continue at 2/3/4.
      PROGRAM GAP_OPEN_FORTRAN_BACKSPACE_VARIANT
      INTEGER I, IOCHK
      CHARACTER*80 LINE
C --- create the data file ---
      OPEN(10, FILE='gap_backspace_variant.dat', STATUS='REPLACE',
     &     FORM='FORMATTED')
      WRITE(10,100) 'LINE 1'
      WRITE(10,100) 'LINE 2'
      WRITE(10,100) 'LINE 3'
      WRITE(10,100) 'LINE 4'
      CLOSE(10)
C --- converted C++ routine opens unit 8 ---
      CALL OPEN_READ_FILE('OLD', 'READ', 'REWIND')
C --- converted C++ routine reads one line (C++ side) ---
      CALL READ_ONE_CPP
C --- native Fortran reads lines 2/3/4 ---
      READ(8,100,ERR=900,END=900) LINE
      PRINT '(A)', TRIM(LINE)
      READ(8,100,ERR=900,END=900) LINE
      PRINT '(A)', TRIM(LINE)
      READ(8,100,ERR=900,END=900) LINE
      PRINT '(A)', TRIM(LINE)
      GOTO 901
  900 CONTINUE
      PRINT '(A)', 'READ FAILED'
  901 CONTINUE
      CLOSE(8)
  100 FORMAT(A)
      END
