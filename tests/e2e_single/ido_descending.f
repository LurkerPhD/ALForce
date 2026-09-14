C gap_ido_descending — DESCENDING implied-DO: (A(I), I=5,1,-1) and (I,I=5,1,-1).
C Round-12 F8: the runtime implied_do/implied_do_ref for_each only iterated
C ascending (_i <= end), so a negative step never ran → the list printed
C NOTHING (empty).  gfortran prints 50 40 30 20 10.
      PROGRAM IDO_DESC
      INTEGER A(5), I
      A = (/ 10, 20, 30, 40, 50 /)
      WRITE(*,*) (A(I), I = 5, 1, -1)
      WRITE(*,*) (I, I = 5, 1, -1)
      END
