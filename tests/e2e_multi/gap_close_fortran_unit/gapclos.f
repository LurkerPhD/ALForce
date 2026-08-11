C gap_close_fortran_unit — converted routine: plain CLOSE of the unit
C that the Fortran driver left open with STATUS='NEW'.
      SUBROUTINE GAPCLOS(IUNIT)
      INTEGER IUNIT
      CLOSE(IUNIT)
      RETURN
      END
