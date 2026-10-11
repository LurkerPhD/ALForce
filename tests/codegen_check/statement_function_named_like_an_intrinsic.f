C CODEGEN_CHECK
C 单元**自己定义**为语句函数的名字就是过程, 不是隐式类型变量 —— 哪怕它的
C 拼写是一个内建名 (AND / OR 都在 src/intrinsics.py 的 INTRINSIC_NAMES 里)。
C
C 语料事实 (NASTRAN-95 ``mis/xfldef.f``): 语句函数 ``AND(I,J)``/``OR(I,J)``。
C round 24 给 `_type_undeclared_vars` 加了一个**按名字**的 INTRINSIC_NAMES 过滤,
C 于是 AND 被当成内建而没进 func_call_names, 又被铸成隐式变量:
C
C     f2c_i4 and_ = {0};                 <- 隐式变量
C     auto and_ = [&](...) { ... }       <- 语句函数 lambda
C   error: redefinition of 'and_'
C
C 判据是发射的文本: lambda 在 (过程被发射), 而同名变量声明不在。宽度不钉 ——
C `IMPLICIT INTEGER (A-Z)` 的默认宽度随 i4/i8 变, 所以负例写成与类型名无关的
C `and_ = {0}` 形态 (隐式变量的初值形态), 在四个配置里都成立。
C CHECK: HAS auto and_ = [&]
C CHECK: HAS auto or_ = [&]
C CHECK: NOT and_ = {0}
C CHECK: NOT or_ = {0}
      PROGRAM GAP_WH_XFDEF
      IMPLICIT INTEGER (A-Z)
      EXTERNAL ANDF, ORF
      INTEGER ANDF, ORF
      AND(I,J) = ANDF(I,J)
      OR(I,J) = ORF(I,J)
      A = AND(1, 0)
      B = OR(0, 1)
      PRINT *, 'A=', A, 'B=', B
      END

      INTEGER FUNCTION ANDF(X, Y)
      INTEGER X, Y
      ANDF = X * Y
      END

      INTEGER FUNCTION ORF(X, Y)
      INTEGER X, Y
      ORF = X * Y
      END
