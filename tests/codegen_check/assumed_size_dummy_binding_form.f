C CODEGEN_CHECK
C 假定大小哑元必须由 void* 槽位**构造**成数组视图, 不是由裸指针强转恢复。
C
C 两种形态只差一个字符:
C
C     f2c::array<f2c_i4, 1> iwork(static_cast<f2c_i4*>(_p_iwork), ...);   <- 视图构造
C     f2c_i4* iwork = static_cast<f2c_i4*>(_p_iwork);                     <- 裸指针
C
C 所以断言用 "name(static_cast<" / NOT "name = static_cast<" —— 正反成对,
C 且**不含宽度**(f2c_i4 在 i8 构建里是 f2c_i8, 钉它会让本文件只在 i4 下成立)。
C
C 为什么必须不是裸指针: 裸指针既没有 .slice() 也没有 operator(), 于是每一个
C 区段操作都成了特例, 而每次修复只覆盖它当初写的那条。
C
C 值断言(区段写落在正确的列、整哑元作实参)由 e2e 的
C assumed_size_dummies_bind_as_a_view.f 承担 —— 编译通过在这里只证明"不再是
C 裸指针", 证明不了"绑定正确"。
C
C 夹具出处(子程序逐字取自语料那一处):
C   SETIW   sgejsv.f:590   IWORK(1:3) = 0            rank-1 整段写
C   SETZ    sbdsvdx.f:775  Z(1:N*2,K+1:NS) = ZERO    rank-2 区段写
C   ISAMAX  sbdsvdx.f:357  整个哑元作实参(表达式形态)
C   SCALED                 D(1:N) = 0                rank-1 区段写
C   PASSD                  CALL SCALED(N, D)        整个哑元作实参(语句形态)
C   CPYH    slaqz2.f:192   H = B(IHI-1:IHI,IHI-2:IHI) rank-2 目标 <- rank-1 视图
C CHECK: HAS iwork(static_cast<
C CHECK: NOT iwork = static_cast<
C CHECK: HAS z(static_cast<
C CHECK: NOT z = static_cast<
C CHECK: HAS d(static_cast<
C CHECK: NOT d = static_cast<
C CHECK: HAS b(static_cast<
C CHECK: NOT b = static_cast<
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

      SUBROUTINE CPYH( B, LDB, IHI, H )
      INTEGER LDB, IHI
      REAL    B(LDB, *), H(2, 3)
      H = B( IHI-1:IHI, IHI-2:IHI )
      END
