C CODEGEN_CHECK
C 语句函数只要被**定义**就是过程, 即使一次也没被调用。
C
C 这是 call-name 收集覆盖不到的形状: `_collect_from_expr` 只在看到 CALL 节点时
C 才把名字加进 func_call_names, 于是"定义了却没调用"的语句函数不在那个集合里,
C `_type_undeclared_vars` 就给它铸一个隐式变量, 和发射器的 lambda 撞名。
C 实测 PRE-EXISTING (all_pass 基线也如此)。语料里没有这个形状, 所以它只能由
C 文本判据守住。
C
C 与 statement_function_named_like_an_intrinsic.f 的区别: 这里 AND 定义后
C **从不被调用**, 判据正是"它仍然是过程"。
C CHECK: HAS auto and_ = [&]
C CHECK: NOT and_ = {0}
      PROGRAM GAP_WH_AND_UNUSED
      IMPLICIT INTEGER (A-Z)
      EXTERNAL ANDF
      INTEGER ANDF
      AND(I,J) = ANDF(I,J)
      B = ANDF(2, 3)
      PRINT *, 'B=', B
      END

      INTEGER FUNCTION ANDF(X, Y)
      INTEGER X, Y
      ANDF = X * Y
      END
