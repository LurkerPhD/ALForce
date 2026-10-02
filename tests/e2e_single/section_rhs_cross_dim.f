! 跨维区段 `Y(1:3) = F(1:3,2)`
!
! 右端区段的下界若被丢掉, 整条复制会错位 —— 判据是与 gfortran 逐值对拍,
! 不是看生成码的形态 (错位一样编得过)。
      PROGRAM P
      INTEGER I
      REAL F(3,5), Y(3)
      DO J = 1, 5
         DO I = 1, 3
            F(I,J) = 10.0*J + I
         END DO
      END DO
      Y = 0.0
      Y(1:3) = F(1:3,2)
      WRITE(*,'(3F7.1)') Y(1), Y(2), Y(3)
      END
