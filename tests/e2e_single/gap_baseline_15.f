C     gap_baseline_15.f — 来源: benchmarks/NASTRAN-95/source/mis/mpyl.f
C     生产周期: baseline (整个 PASS 集合的混合构建)  失败: BUILD_FAIL
C       f2c_log/baseline.log 唯一编译错误:
C         mpyl.cpp: In function 'void norm_(void*, void*)':
C         mpyl.cpp:65:22: error: 'ncolb' was not declared in this scope
C         mpyl.cpp:67:26: error: 'nrowa' was not declared in this scope
C         mpyl.cpp:70:30: error: 'ncola' was not declared in this scope
C     Fortran:   通过 (gfortran 编译运行 exit 0, stdout 自检 PASS)
C     alforce:   失败 (生成的 gapent_ 函数报 'ncolb' was not declared,
C                 g++ 列偏移 22 与生产 mpyl.cpp:65:22 完全一致)
C
C 命名: gap_baseline_15 —— 第 15 次尝试 (前 14 次均被弃用)。
C 前 14 次全部基于 "ENTRY shared-tail 死代码复制" 路径: NORM 内
C   'IF (Y(1).EQ.0.0) GO TO 15' 的 label 15 落在自身终止 RETURN 上,
C   shared-tail 扫描把后续 ENTRY (CROSS/MPYLT) 代码复制进 norm_ 作
C   死代码, 死代码引用未声明的 ncola/nrowa/ncolb → BUILD_FAIL。
C
C 【第 15 次换思路】完全去掉死代码/GOTO/shared-tail 触发条件。
C 生产 mpyl.f 的本质: ENTRY NORM (X,Y) 的形参列表缺 NCOLA/NROWA/NCOLB
C (父程序 MPYL 的形参), 而 norm_ 体内(无论死代码与否)引用这三个
C 标识符。最小复现: SUBROUTINE GAPB (A,C,NCOLB) + ENTRY GAPENT (A,C)
C —— ENTRY 形参同样缺 NCOLB, ENTRY 体内 DO 循环直接引用 NCOLB。
C 生成的 gapent_ 函数报 'ncolb' was not declared in this scope,
C 与生产 mpyl.cpp:65:22 同函数类型 (ENTRY 拆分函数)、同变量名、
C 同列偏移 22。
C
C 根因 (src/lowering/entry_hir.py lower_entry):
C   1. ENTRY 继承父程序形参为局部 CppVarDecl ("Inherit parent params
C      as local variables", ~440 行): NCOLB 被声明为 f2c_integer
C      ncolb = {0} 加入 entry_implicit_decls。
C   2. unused-decl removal (~604-626 行, 由 2ede5b59 引入) 用
C      _collect_var_refs (31-77 行) 收集 body 中非声明语句的变量
C      引用; 但 DO 循环 lowering 把循环边界存进 CppFor.cond_obj 的
C      CppLiteral(value="ncolb") (字符串字段), 而 _collect_var_refs
C      的 dataclass walk 跳过 str 字段 → 漏收集 ncolb →
C      声明的 f2c_integer ncolb 被误判 unused 而删除 →
C      'ncolb' was not declared in this scope。
C   3. 循环变量 n、l 因 CppVariableRef / CppFortranArrayRef 被收集
C      而保留 (n、l 的声明在生成代码中存在), 只有 ncolb 声明被删
C      —— 与生产 norm_ 只报 ncolb/nrowa/ncola 三个维度变量、
C      不报 n/l/m 的模式完全一致。
C
C 修复方向 (供 TDD, 根因级):
C   _collect_var_refs 需额外收集 CppFor 的控制流变量引用:
C   1. CppFor.init / CppFor.incr 字符串中的标识符 (如 "n = 1" → n),
C   2. CppFor.cond_obj 中 CppLiteral.value 里的标识符 (如
C      CppLiteral("ncolb") → ncolb, 仅当 value 为纯标识符时),
C   或让 DO 循环 lowering 把循环边界改为 CppVariableRef 节点而非
C   字符串 CppLiteral。修复后 gapent_ 保留 ncolb 声明 → 编译通过
C   → 输出与 Fortran 一致。
C   本案例不涉及 shared-tail/死代码, 修复范围远小于前 14 次案例,
C   且不会与其它 ENTRY 场景冲突。
      SUBROUTINE GAPB (A,C,NCOLB)
      DIMENSION A(2,2),C(2,2)
      C(1,1) = NCOLB
      RETURN
      ENTRY GAPENT (A,C)
      DO 10 N= 1,NCOLB
      DO 10 L= 1,2
      C(N,L) = C(N,L)+A(N,L)
   10 CONTINUE
      RETURN
      END
      PROGRAM MAIN
      REAL A(2,2),C(2,2)
      A(1,1)=1.0
      A(1,2)=2.0
      A(2,1)=3.0
      A(2,2)=4.0
      CALL GAPB (A,C,1)
      PRINT *, "C11=", C(1,1)
      IF (C(1,1).EQ.1.0) THEN
        PRINT *, "PASS"
      ELSE
        PRINT *, "FAIL"
      END IF
      END
