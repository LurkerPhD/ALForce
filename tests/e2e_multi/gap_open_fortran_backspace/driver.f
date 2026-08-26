C gap_open_fortran_backspace — driver: create a 4-line file, then let the
C converted C++ routines OPEN unit 8, READ one line (C++ side) and later
C BACKSPACE unit 8 (C++ side), with native Fortran READS interleaved.
C
C Pure-Fortran run:  READ_ONE consumes line 1 (C++-side read is the same
C   unit connection in pure Fortran), Fortran READS get lines 1 and 2,
C   BACKSPACE steps back one record (to line 2), the final READ gets
C   line 2 → stdout: LINE1 / LINE2 / LINE2.
C Mixed run:         the C++ BACKSPACE computes its target from the C++
C   FILE* position (after READ_ONE_CPP → line 1), syncs the Fortran
C   connection back to that offset, and the final Fortran READ gets
C   line 1 again → stdout: LINE1 / LINE2 / LINE1 (DIFF).
C
C Source: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90 (FILE_OPEN) +
C        LK1/L1U/NEXTC.f90 (READ + BACKSPACE(IN1))
C Prod cycle: UTIL/FILE_OPEN  Failure: DIFF
      PROGRAM GAP_OPEN_FORTRAN_BACKSPACE
      INTEGER I, IOCHK
      CHARACTER*80 LINE
C --- create the data file ---
      OPEN(10, FILE='gap_backspace.dat', STATUS='REPLACE',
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
C --- native Fortran reads lines 1 and 2 ---
      READ(8,100,ERR=900,END=900) LINE
      PRINT '(A)', TRIM(LINE)
      READ(8,100,ERR=900,END=900) LINE
      PRINT '(A)', TRIM(LINE)
C --- converted C++ routine BACKSPACEs unit 8 ---
      CALL BACKSPACE_CPP
C --- native Fortran reads the record after the BACKSPACE ---
      READ(8,100,ERR=900,END=900) LINE
      PRINT '(A)', TRIM(LINE)
      GOTO 901
  900 CONTINUE
      PRINT '(A)', 'READ FAILED'
  901 CONTINUE
      CLOSE(8)
  100 FORMAT(A)
      END
