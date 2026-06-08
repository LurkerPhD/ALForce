      program main

      implicit none
      integer i, USED, PAGSIZ, NOFP, LEFT, POOLEN, NEED
      PAGSIZ = 4
      NOFP = 1
      POOLEN = 10

  110 USED = PAGSIZ*NOFP ! 4
        print*,'im in'
      LEFT = POOLEN - USED ! 6
      NEED = NOFP*7 ! 7
      IF ( NEED.LE.LEFT ) GOTO 120
        NOFP = NOFP - 1
        GOTO 110
  120 continue

      print*,'im out'

        end program