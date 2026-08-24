      SUBROUTINE CHECK_FORM(UNT)
      INTEGER UNT, I, J, IO
      REAL(8) V
      CHARACTER*20 F
      READ(UNT, IOSTAT=IO) I, J, V
      INQUIRE(UNT, FORM=F)
      WRITE(*,*) 'FORM=', F, ' IOSTAT=', IO
      IF (IO .EQ. 0) WRITE(*,*) 'rec:', I, J, V
      END
