C     Test: Fortran 1H1 carriage control character in FORMAT
C     Extracted from: benchmarks/NASTRAN-95/source/mis/alg19.f
C
C     In Fortran, when a FORMAT starts with 1H1, the '1' is a
C     carriage control character meaning "new page" (form feed).
C     The '1' should NOT appear as a visible character in the output.
C
C     Bug: alforce's fortran_format_to_printf in runtime/write.h
C     copies the '1' from 1H1 literally into the printf format string,
C     causing it to be printed as a visible character instead of
C     being used as form feed carriage control.
C
      SUBROUTINE CARR_TEST
      WRITE (6,10)
   10 FORMAT (1H1, 9X, 'DATA INTERFACING ROUTINE')
      WRITE (6,20)
   20 FORMAT (1H1)
      WRITE (6,30) 123
   30 FORMAT (1H1, 'VALUE =', I4)
      END

      PROGRAM MAIN
      CALL CARR_TEST
      END
