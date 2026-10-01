C CODEGEN_CHECK
C 同名程序单元共存时, **表达式维度**(X(5*NMAX))不许塌成 0。
C
C 缺陷(edd 门禁 TEST 5, Reference-LAPACK all-C++):
C
C * TESTING/EIG/schkee.cpp:131 生成 f2c::arr<f2c_r4> x(0);, 而源码是
C   X( 5*NMAX )(NMAX = PARAMETER (NMAX=132))。同一语句里的 TAUA(NMAX)/
C   TAUB(NMAX) 都是 132 —— **只有含乘法的那个塌了**。
C   后果: sckglm/scklse 拿它当实参后写 x[0] -> SIGSEGV, 8 个测试
C   (glm/lse, s/d/c/z 各两个)。
C * BLAS/TESTING/sblat2.cpp 生成 aa(0)、xx(0)、yy(0)(源 AA(NMAX*NMAX)、
C   XX(NMAX*INCMAX)、YY(NMAX*INCMAX))。YY 指针为 NULL, smvch_ 解引用 ->
C   SIGSEGV, 8 个 BLAS 测试器全挂。
C
C 根因: 占位符的"补写"打在了错的对象上, 三处叠加:
C
C 1. src/passes/ast_to_hir.py:1746 —— 表达式维度界(d.upper_expr, 如 5*NMAX)
C    在类型映射层无法表示, 于是**有意**写入占位符 "0", 注释声明"权威值由
C    DeclResolutionPass 从 HIR 表达式重算"。
C 2. src/symbol_table.py:76-79(enter_scope) —— per-unit scope dict 只按
C    **单元名**做键, 因此两个文件都含 PROGRAM SCHKEE 时**共用同一个 dict**,
C    后者的 x 覆盖前者的 x(同一 key)。
C 3. src/passes/decl_resolution.py:143 的重算只遍历 gs.items_each_scope() ——
C    而第一个文件的 HirSymbol 已被挤出该 dict, 成了**孤儿**, 永远留着 "0"。
C    lowering 读的正是这个孤儿。
C
C 于是"谁先进入 scope dict 谁坏", 且**与批处理规模无关**: 两个 7 行文件就能
C 复现。LAPACK 里 32 位版先注册, 所以 schkee.cpp/sblat2.cpp 坏, 而
C schkee_64.cpp/sblat2_64.cpp 正确。
C
C 这解释了为什么单文件转译永远是对的、为什么"两个不同名的文件一起转译"是个
C 假对照 —— 单元名不同就不冲突(反向对照见同目录的 c.f)。
C
C 为什么两个源文件必须分开: 合并进一个文件就不是同名单元了。本目录两份用
C **同一个单元名、同一批变量名**, 只有 X 的维度表达式不同(2*NMAX / 7*NMAX),
C 使断言各自唯一 —— 混合核对无法表达"每份各自…"。
C
C 夹具是 TESTING/EIG/schkee.F:1094-1095 那句的最小复现: 一条跨 $ 续行的声明
C 语句, 其中只有 X 的界是表达式, 其余(TAUA/TAUB)都是纯标识符 —— 语料里
C "同样的邻居都是对的、只有复合界坏了"正是判别点, 所以邻居也要断言。
C CHECK: HAS 2 * nmax
C CHECK: HAS 132, 12
C CHECK: HAS 500
      PROGRAM SCHKEE
      INTEGER            NMAX
      PARAMETER          ( NMAX = 132 )
      REAL               D( NMAX, 12 ), RESULT( 500 ), TAUA( NMAX ),
     $                   TAUB( NMAX ), X( 2*NMAX )
      X( 1 ) = 1.0
      TAUA( 1 ) = X( 1 )
      END
