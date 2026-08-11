      SUBROUTINE GAPOPN(IS)
C Corresponds to NASTRAN mds/dsopff.f: OPEN DIRECT UNFORMATTED file.
      IS = 0
      OPEN (UNIT=22, FILE='mix2.dat', RECL=64, FORM='UNFORMATTED',
     &      ACCESS='DIRECT', IOSTAT=IS, STATUS='UNKNOWN')
      RETURN
      END
