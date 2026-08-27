      PROGRAM DRIVER
      USE M
      IMPLICIT NONE
      ALLOCATE(P(3))
      ALLOCATE(P(1)%A(3))
      P(1)%A(1) = 1.0D0
      P(1)%A(2) = 2.0D0
      P(1)%A(3) = 3.0D0
      CALL SUB_WRITE
      WRITE(*,*) 'P1_I =', P(1)%I, 'P2_I =', P(2)%I, 'P3_I =', P(3)%I
      WRITE(*,*) 'A1 =', P(1)%A(1), 'A2 =', P(1)%A(2), 'A3 =', P(1)%A(3)
      WRITE(*,*) 'SIZEOF_T =', SIZEOF(P(1))
      DEALLOCATE(P(1)%A)
      DEALLOCATE(P)
      END PROGRAM
