C 假定大小哑元上的区段写必须用**声明的主维**, 不是区段长度。
C
C 夹具出处: sbdsvdx.f:775  Z(1:N*2,K+1:NS) = ZERO。
C
C 主维用声明的 LDZ(=6), 不是区段长度 —— 用区段长度会假定连续步长而写进错误
C 的列。R23 量过: 错值 42.0/13.0 vs gfortran 的 24.0/34.0。
C
C 同时覆盖 S(K+1:NS) = 7.0 —— 同一子程序里对**局部**数组的区段写, 走的是
C 另一条路径(局部量是 owning 数组, 不是 from-void* 的视图)。两条都要对,
C 所以放在同一个子程序里。
C
C 与 assumed_size_dummies_bind_as_a_view.f 分开: 那条钉的是"绑定成视图"
C (裸指针形态编译不过), 这条钉的是"区段写的列算对了"。一个夹具只证明一件事,
C 红了才知道是哪一件。
      PROGRAM V
      INTEGER :: I, J
      REAL    :: Z(6, 4)
      DO J = 1, 4
         DO I = 1, 6
            Z(I, J) = -1.0
         END DO
      END DO
      CALL SETZ( Z, 6, 3, 2, 4 )
      WRITE(*,'(24F6.1)') ((Z(I,J), I = 1, 6), J = 1, 4)
      END PROGRAM V

      SUBROUTINE SETZ( Z, LDZ, N, K, NS )
      INTEGER :: LDZ, N, K, NS
      REAL    :: Z(LDZ, *)
      REAL    :: S(4)
      S(1:4) = -1.0
      Z( 1:N*2, K+1:NS ) = 0.0
      S( K+1:NS ) = 7.0
      WRITE(*,'(4F6.1)') S
      END SUBROUTINE SETZ
