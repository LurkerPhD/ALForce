C opener.f — converted to C++ by alforce (f2c_convert.txt)
      SUBROUTINE OPENER
      OPEN (UNIT=11, FILE='gap_open_read.dat', STATUS='REPLACE',
     &      FORM='FORMATTED')
      WRITE (11, 100) 'HELLO WORLD'
  100 FORMAT (A)
      REWIND (11)
      END
