C gap_open_fortran_write_overwrite — driver: converted C++ routine opens a
C formatted SEQUENTIAL file (unit 8) and writes a line; the Fortran driver
C then keeps writing to the same unit, closes it, and reads the file back.
C
C Pure-Fortran run:  OPEN + both WRITEs go through libgfortran — one unit
C   connection, one shared file offset.  File contains both lines, stdout
C   prints both lines.
C Mixed run:         OPEN_WRITE_FILE is converted to C++ — f2c::open opens
C   the file via its own FILE* and then registers a SECOND connection with
C   libgfortran (register_with_fortran_runtime).  The two runtimes own
C   INDEPENDENT file descriptors with independent offsets: the C++ WRITE
C   lands on the f2c fd, the Fortran WRITE overwrites from offset 0 on the
C   gfortran fd, and the final file (and the read-back stdout) contains
C   only the Fortran line.
C
C Source: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90 (FILE_OPEN) +
C        MAIN/MYSTRAN_FILES.f90 (Fortran WRITE(F06, ...) after FILE_OPEN)
C Prod cycle: UTIL/FILE_OPEN  Failure: DIFF (103_one_subcase.bdf, 21 diffs —
C            F06 STIME/Version header missing, binary garbage in file)
      PROGRAM GAP_OPEN_FORTRAN_WRITE_OVERWRITE
      CHARACTER*80 LINE
      INTEGER IOS
C --- remove any stale output file so STATUS='NEW' succeeds ---
      OPEN(10, FILE='gap_out.txt', STATUS='OLD', IOSTAT=IOS, ERR=100)
      CLOSE(10, STATUS='DELETE')
  100 CONTINUE
C --- converted C++ routine opens unit 8 (NEW, FORMATTED, WRITE) ---
      CALL OPEN_WRITE_FILE
C --- Fortran side keeps writing to the same unit ---
      WRITE(8, '(A)') 'SECOND LINE FROM FORTRAN'
      CLOSE(8)
C --- read the file back and print its contents ---
      OPEN(9, FILE='gap_out.txt', STATUS='OLD')
      DO I = 1, 10
         READ(9, '(A)', END=200) LINE
         PRINT '(A)', TRIM(LINE)
      ENDDO
  200 CONTINUE
      CLOSE(9)
      END
