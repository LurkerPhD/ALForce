C 与 a.f **同名**的 PROGRAM SCHKEE, 同一批变量名, 只有 X 的维度表达式不同
C (7*NMAX 而非 2*NMAX) —— 同名才是触发条件, 表达式不同使断言各自唯一。
C 邻居维度(D/TAUA/TAUB/RESULT)在两份里同值, 断言一次即可(见 a.f)。
C CHECK: HAS 7 * nmax
      PROGRAM SCHKEE
      INTEGER            NMAX
      PARAMETER          ( NMAX = 132 )
      REAL               D( NMAX, 12 ), RESULT( 500 ), TAUA( NMAX ),
     $                   TAUB( NMAX ), X( 7*NMAX )
      X( 1 ) = 2.0
      TAUA( 1 ) = X( 1 )
      END
