      SUBROUTINE AF (F,N,A,B,C,C1,C2,C3,T1,T3,T5,JUMP)
C
C     THIS AREA INTEGRATION ROUTINE IS USED IN TRIM6, TRPLT1 AND TRSHL
C     IT COMPUTES THE F FUNCTION, AND CONSTANTS C1, C2, C3
C
      REAL             F(N,N)
      DOUBLE PRECISION FAC(20), TEMP
      DATA FAC / 1.D0,1.D0, 2.D0,6.D0, 2.4D1,  1.2D2, 7.2D2, 5.04D3,
     1           4.032D4,       3.6288D5,     3.6288D6,     3.99168D7,
     2           4.790016D8,    6.227021D9,   8.7178291D10, 1.307674D12,
     3           2.092279D13,   3.556874D14,  6.402374D15,  1.216451D17/
C
      IF (JUMP .GT. 0) GO TO 30
      IF (N .GT. 18) STOP 'IN AF'
      DO 10 I=1,N
      DO 10 J=1,N
  10  F(I,J)=0.0
      DO 20 I=1,N
      I1=I
      DO 15 J=1,I
      TEMP = DBLE(C**J) * FAC(I1) / FAC(I+2)
      TEMP = DBLE(A**I1-(-B)**I1) * TEMP * FAC(J)
      F(I1,J) = SNGL(TEMP)
      I1=I1-1
  15  CONTINUE
  20  CONTINUE
      IF (JUMP .LT. 0) RETURN
C
  30  AB=A-B
      IF (A .EQ. B .AND. A .NE. 0.0) AB=A+B
      IF (AB .EQ. 0.0) CALL MESAGE (-37,0,0)
      C1=(T1*A-T3*B)/AB
      C2=(T3-T1)/AB
      C3=(T5-C1)/C
      RETURN
      END

      SUBROUTINE MESAGE (N1,N2,N3)
      INTEGER N1,N2,N3
      WRITE(6,*) 'MESAGE called:', N1, N2, N3
      RETURN
      END

      PROGRAM MAIN
      REAL F(5,5)
      REAL A,B,C,C1,C2,C3,T1,T3,T5
      INTEGER JUMP
C
      A = 2.0
      B = 1.0
      C = 4.0
      T1 = 10.0
      T3 = 20.0
      T5 = 5.0
      N = 5
C
C     TEST 1: JUMP=0 -> compute F and C1,C2,C3
      JUMP = 0
      CALL AF(F,N,A,B,C,C1,C2,C3,T1,T3,T5,JUMP)
      WRITE(6,*) 'C1=', C1, 'C2=', C2, 'C3=', C3
      WRITE(6,*) 'F(1,1)=', F(1,1), 'F(5,5)=', F(5,5)
C
C     TEST 2: JUMP=1 -> skip F, compute C1,C2,C3 only
      JUMP = 1
      A = 3.0
      B = 2.0
      C = 5.0
      T1 = 15.0
      T3 = 25.0
      T5 = 8.0
      CALL AF(F,N,A,B,C,C1,C2,C3,T1,T3,T5,JUMP)
      WRITE(6,*) 'C1=', C1, 'C2=', C2, 'C3=', C3
      END
