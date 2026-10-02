! `MAX` 出现在**声明维界**里 (`A(0:MAX(2*2+6,25),23)`) 时也要正确。
! (i8 下这个界须按新宽度重算, 否则整型/字符数组声明会错。) 
      PROGRAM GAPMAXDIM
      IMPLICIT NONE
      INTEGER I, J
      CHARACTER(16) :: A(0:MAX(2*2+6,25), 23)
      DO I = 0, MAX(2*2+6,25)
         DO J = 1, 23
            A(I,J) = ' '
         ENDDO
      ENDDO
      A(0,1) = 'BAR'
      WRITE(*,*) A(0,1)
      END PROGRAM GAPMAXDIM
