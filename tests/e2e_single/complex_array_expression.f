C 复数数组表达式: 复数标量 * CONJG(区段), 以及 数组 * 复数标量。
C
C 语料: benchmarks/lapack/SRC/claqz2.f:185
C   A(KWTOP:KWBOT,KWTOP-1) = A(KWTOP,KWTOP-1)*CONJG(QC(1,1:JW-ND))
C 三层叠加: conjg 无数组重载 -> operator*(S,arr) 的 enable_if 挡掉复数标量
C -> operator*(arr,S) 同一个 enable_if。
      PROGRAM CARR
      INTEGER            N, I
      PARAMETER          ( N = 3 )
      COMPLEX            A( N ), QC( N ), Z, S
      A( 1 ) = (  1.0,  2.0 )
      A( 2 ) = (  3.0, -4.0 )
      A( 3 ) = ( -1.0,  0.5 )
      QC( 1 ) = (  1.0,  1.0 )
      QC( 2 ) = (  2.0, -1.0 )
      QC( 3 ) = (  0.0, -2.0 )
      Z = ( 1.0, 1.0 )
      S = A( 1 )
      A( 1:N ) = S*CONJG( QC( 1:N ) )
      DO 10 I = 1, N
         WRITE( 6, '(A,I1,A,F8.4,A,F8.4,A)' ) ' conjg(', I, ') = (',
     &     REAL(A(I)), ',', AIMAG(A(I)), ' )'
   10 CONTINUE
      A( 1:N ) = A( 1:N )*Z
      DO 20 I = 1, N
         WRITE( 6, '(A,I1,A,F8.4,A,F8.4,A)' ) ' timesz(', I, ') = (',
     &     REAL(A(I)), ',', AIMAG(A(I)), ' )'
   20 CONTINUE
      END
