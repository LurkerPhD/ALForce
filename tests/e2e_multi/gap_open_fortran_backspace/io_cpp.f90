! gap_open_fortran_backspace — converted C++ routines open a formatted
! SEQUENTIAL file, READ from it (C++ side) and then BACKSPACE on it, with
! a native-Fortran driver interleaving its own READS on the same unit.
!
! Source: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90 (FILE_OPEN) +
!        LK1/L1U/NEXTC.f90 (READ + BACKSPACE(IN1) on the input unit)
! Prod cycle: UTIL/FILE_OPEN  Failure: DIFF (103_one_subcase.bdf, 21 diffs)
! Root cause: FILE_OPEN (C++) opens the input unit → unit carries a C++
! FILE* AND a second connection registered with libgfortran.  When a
! converted routine later executes BACKSPACE on that unit, the C++ side
! computes the record target from the C++ FILE* position, which is NOT
! where the Fortran runtime has been reading — then sync_position_to_fortran
! closes/reopens the Fortran connection at the wrong offset, so the next
! native Fortran READ resumes mid-file and cards are skipped (MYSTRAN
! LOADB0/LOADB bulk-data scan drops lines, LMATL stays 0, BD_MAT1 aborts
! with 'TOO MANY MAT1 ENTRIES; LIMIT = 0').
      SUBROUTINE OPEN_READ_FILE (STATUS, ACTION, POSITION)
      CHARACTER*(*) STATUS
      CHARACTER*(*) ACTION
      CHARACTER*(*) POSITION
      OPEN (8, FILE='gap_backspace.dat', STATUS=STATUS, FORM='FORMATTED', &
            ACTION=ACTION, POSITION=POSITION)
      RETURN
      END

      SUBROUTINE READ_ONE_CPP
      CHARACTER*80 LINE
      INTEGER IOCHK
      READ (8, '(A)', IOSTAT=IOCHK) LINE
      RETURN
      END

      SUBROUTINE BACKSPACE_CPP
      BACKSPACE (8)
      RETURN
      END
