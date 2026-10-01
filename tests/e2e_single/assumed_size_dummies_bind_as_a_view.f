C 假定大小哑元必须是**非拥有数组视图**, 不是裸指针。
C
C REAL A(LDA,*) / INTEGER IWORK(*) 的最后一维长度未知, C++ 侧原本按**裸指针**
C 恢复:
C
C     f2c_i4* iwork = static_cast<f2c_i4*>(_p_iwork);
C
C 裸指针既没有 .slice() 也没有 operator(), 于是**每一个区段操作**都成了特例 ——
C 读、列/行区段、整段写各自需要一条裸存储路径, 而每次修复只覆盖它当初写的那条:
C
C     sgejsv.cpp:150: error: request for member 'slice' in 'iwork', which is of
C       non-class type 'f2c_i4*' {aka 'int*'}
C         iwork.slice(f2c::range{1, 3}) = 0;      <- sgejsv.f:590 IWORK(1:3) = 0
C     sbdsvdx.cpp:413: error: 'z' cannot be used as a function
C         z(_lv0, _lv1) = zero;                   <- sbdsvdx.f:775 Z(1:N*2,K+1:NS)=ZERO
C     sbdsvdx.cpp:153: error: cannot convert 'f2c::arr<float, 1>' to 'void*'
C         i = F2C_ABI_PROC(isamax)(f2c_arg(n), d, ...);   <- ISAMAX(N,D,1)
C
C **编译本身就是判据**: 上面三行正是编译错。所以这条做成可运行程序 ——
C 编得过就证明不是裸指针, 再与 gfortran 对拍证明区段写落到了正确的列。
C
C 夹具出处(子程序逐字取自语料那一处):
C   SETIW   sgejsv.f:590   IWORK(1:3) = 0          rank-1 整段写
C   SETZ    sbdsvdx.f:775  Z(1:N*2,K+1:NS) = ZERO  rank-2 区段写
C   SCALED  D(1:N) = 0                             rank-1 区段写
C   PASSD   CALL SCALED(N, D)                      整个哑元作实参(语句形态)
C   AMAX    sbdsvdx.f:357  I = ISAMAX(N, D, 1)     整个哑元作实参(表达式形态)
C   CPYH    slaqz2.f:192   H = B(IHI-1:IHI,IHI-2:IHI) rank-2 目标 <- rank-1 视图
      PROGRAM ASSUMED
      INTEGER IWORK( 8 ), N, I, ISAMAX
      REAL    D( 8 ), Z( 6, 4 ), B( 6, 4 ), H( 2, 3 )
      EXTERNAL ISAMAX
      N = 5
      DO I = 1, 8
         IWORK( I ) = 99
         D( I ) = REAL( I )
      END DO
      DO I = 1, 24
         Z( MOD(I-1,6)+1, (I-1)/6+1 ) = -1.0
         B( MOD(I-1,6)+1, (I-1)/6+1 ) = REAL( I )
      END DO
      H( 1, 1 ) = -7.0
      H( 2, 1 ) = -8.0
      H( 1, 2 ) = -9.0
      H( 2, 2 ) = -10.0
      H( 1, 3 ) = -11.0
      H( 2, 3 ) = -12.0

      CALL SETIW( IWORK, N )
      WRITE( 6, '(A,8I4)' ) ' iwork:', ( IWORK( I ), I = 1, 8 )
      CALL SETZ( Z, 6, 2, 1, 4 )
      WRITE( 6, '(A,6F6.1)' ) ' z col2:', ( Z( I, 2 ), I = 1, 6 )
      CALL SCALED( N, D )
      WRITE( 6, '(A,8F6.1)' ) ' scaled:', ( D( I ), I = 1, 8 )
      DO I = 1, 8
         D( I ) = REAL( I )
      END DO
      CALL PASSD( N, D )
      WRITE( 6, '(A,8F6.1)' ) ' passd:', ( D( I ), I = 1, 8 )
      I = ISAMAX( N, D, 1 )
      WRITE( 6, '(A,I4)' ) ' amax:', I
      CALL CPYH( B, 6, 3, H )
      WRITE( 6, '(A,6F7.1)' ) ' h:', ( ( H( I, J ), I=1, 2 ), J=1, 3 )
      END

      SUBROUTINE SETIW( IWORK, N )
      INTEGER N
      INTEGER IWORK(*)
      IWORK(1:3) = 0
      END

      SUBROUTINE SETZ( Z, LDZ, N, K, NS )
      INTEGER LDZ, N, K, NS
      REAL    Z(LDZ, *)
      Z( 1:N*2, K+1:NS ) = 0.0
      END

      INTEGER FUNCTION ISAMAX( N, D, INC )
      INTEGER N, INC, I, BEST
      REAL    D(*)
      BEST = 1
      DO I = 2, N
         IF ( ABS(D(1+(I-1)*INC)) .GT. ABS(D(1+(BEST-1)*INC)) ) BEST = I
      END DO
      ISAMAX = BEST
      END

      SUBROUTINE SCALED( N, D )
      INTEGER N
      REAL    D(*)
      D( 1:N ) = 0.0
      END

      SUBROUTINE PASSD( N, D )
      INTEGER N
      REAL    D(*)
      CALL SCALED( N, D )
      END

      SUBROUTINE CPYH( B, LDB, IHI, H )
      INTEGER LDB, IHI
      REAL    B(LDB, *), H(2, 3)
      H = B( IHI-1:IHI, IHI-2:IHI )
      END
