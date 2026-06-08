      SUBROUTINE TIMAL3
      REAL             B(1),  C(1),  D(1)
      DOUBLE PRECISION AD(2), BD(1), CD(1), DD(1)
      COMPLEX          AC(1), BC(1), CC(1), DC(1)
C
      COMMON /BLANK /  N,M
      COMMON /ZZZZZZ/  A(1)
C
      EQUIVALENCE     (A(1),AC(1),AD(1), B(1),BC(1),BD(1),
     1                 C(1),CC(1),CD(1), D(1),DC(1),DD(1))

      DO 360 I = 1,N
      DO 370 J = 1,M
      L = I + J - 1
      DD(J  ) = AD(I)*BD(L  ) - AD(I+1)*BD(L+1) + CD(J  )
      DD(J+1) = AD(I)*BD(L+1) + AD(I+1)*BD(L  ) + CD(J+1)
  370 CONTINUE
  360 CONTINUE
C
  999 RETURN
      END

      program nn23
        call TIMAL3
        print*,'hello world!'
        end