! gap_open_fortran_write_overwrite — converted routine: opens unit 8 on a
! formatted SEQUENTIAL file the way MYSTRAN FILE_OPEN opens the F06 output
! file (STATUS='NEW', FORM='FORMATTED', ACTION='WRITE', POSITION='REWIND')
! and writes the first line.  After it returns, the Fortran driver writes
! more lines to the same unit.
!
! Source: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90 (FILE_OPEN)
! Prod cycle: UTIL/FILE_OPEN  Failure: DIFF
! Root cause: f2c::open registers a second connection with libgfortran; the
! two runtimes then own independent file descriptors with independent
! offsets, so the Fortran-side WRITE overwrites the C++-side data.
      SUBROUTINE OPEN_WRITE_FILE
      OPEN(8, FILE='gap_out.txt', STATUS='NEW', FORM='FORMATTED', &
           ACTION='WRITE', POSITION='REWIND')
      WRITE(8, '(A)') 'FIRST LINE FROM CXX'
      RETURN
      END
