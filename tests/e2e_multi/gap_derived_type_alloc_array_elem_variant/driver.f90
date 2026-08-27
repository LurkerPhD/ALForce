      PROGRAM DRIVER
      USE M
      IMPLICIT NONE
      ALLOCATE(P(3))
      CALL SUB_WRITE
      WRITE(*,*) 'P1_I =', P(1)%I, 'P2_I =', P(2)%I, 'P3_I =', P(3)%I
      WRITE(*,*) 'A1 =', P(1)%A(1), 'A2 =', P(1)%A(2), 'A3 =', P(1)%A(3)
      CALL SUB_CLEAN
      DEALLOCATE(P)
      END PROGRAM
