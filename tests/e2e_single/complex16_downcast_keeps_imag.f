C CMPLX(z16) -> COMPLEX 的降级必须保留虚部。
C
C 语料: benchmarks/lapack/SRC/zlag2c.f 末行 SA(I,J) = CMPLX(A(I,J)),
C 是 zcposv 混合精度迭代精化的第一步。虚部丢掉 => CPOTRF 解错矩阵
C => 收敛判据永不满足(ITER=-31), zctest 的 ZCPOSV 段 80/416。
      PROGRAM DOWNCAST
      INTEGER            I, J
      COMPLEX*16         A( 2, 2 )
      COMPLEX            SA( 2, 2 )
C     行主序填, 与语料一致(列主序存储, 这里按 (i,j) 写)
      A( 1, 1 ) = ( 4.0d0,  0.0d0 )
      A( 2, 1 ) = ( 1.0d0, -1.0d0 )
      A( 1, 2 ) = ( 1.0d0,  1.0d0 )
      A( 2, 2 ) = ( 3.0d0,  0.0d0 )
      DO 20 J = 1, 2
         DO 10 I = 1, 2
            SA( I, J ) = CMPLX( A( I, J ) )
   10    CONTINUE
   20 CONTINUE
      DO 40 J = 1, 2
         DO 30 I = 1, 2
            WRITE( 6, '(A,I1,A,I1,A,F8.4,A,F8.4,A)' )
     &        ' sa(', I, ',', J, ') = (', REAL(SA(I,J)), ',',
     &        AIMAG(SA(I,J)), ' )'
   30    CONTINUE
   40 CONTINUE
      END
