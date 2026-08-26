! gap_open_fortran_backspace_variant — converted C++ routines OPEN a
! formatted SEQUENTIAL file and READ one line (C++ side), with a
! native-Fortran driver continuing its own READS on the same unit.
! Discriminates the READ-side position sync: a fix that only handles
! BACKSPACE leaves the Fortran runtime at the OPEN-time offset and the
! first Fortran READ re-reads LINE 1.
      SUBROUTINE OPEN_READ_FILE (STATUS, ACTION, POSITION)
      CHARACTER*(*) STATUS
      CHARACTER*(*) ACTION
      CHARACTER*(*) POSITION
      OPEN (8, FILE='gap_backspace_variant.dat', STATUS=STATUS, FORM='FORMATTED', &
            ACTION=ACTION, POSITION=POSITION)
      RETURN
      END

      SUBROUTINE READ_ONE_CPP
      CHARACTER*80 LINE
      INTEGER IOCHK
      READ (8, '(A)', IOSTAT=IOCHK) LINE
      RETURN
      END
