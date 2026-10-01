C CODEGEN_CHECK
C R72 红线: 语句函数的调用必须用它**自己声明的**类型, 不能退回隐式类型。
C
C CABSMAX 声明为 DOUBLE PRECISION, 但如果被当成隐式 REAL 用,
C MAX(CABSMAX(F),CABSMAX(G)) 会选 max_real 把两个 double 截成 4 字节 ——
C 静默错值, 不是编译错。所以这条断言的是助手的选择, 且正反成对。
C
C 型别选择由 src/type_mapping.py 的 type-directed 表决定, 与宽度无关
C (DOUBLE PRECISION 在 i4/i8 下都是 f2c_r8), 所以断言不带限定。
C CHECK: HAS max_double
C CHECK: NOT max_real
      SUBROUTINE STMTFUNC( FF, GG, CCC )
      COMPLEX*16         FF, GG
      DOUBLE PRECISION   CCC, CABSMAX, ABSSQ
      CABSMAX( Z ) = MAX( ABS( DBLE( Z ) ), ABS( DIMAG( Z ) ) )
      ABSSQ( Z ) = DBLE( Z )**2 + DIMAG( Z )**2
      CCC = MAX( CABSMAX( FF ), CABSMAX( GG ) )
      RETURN
      END
