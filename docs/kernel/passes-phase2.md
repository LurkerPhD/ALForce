# Pass 管线 Phase 2：语义求解（Pass 8 `semantic-solve`）

Pass 8（`SemanticSolvePass`，入口 [`src/passes/semantic_solve.py`](../../src/passes/semantic_solve.py)）承接 Phase 1 收集的 `SemanticBuilder` 状态，在各守卫分支上完成常量折叠、`PARAMETER` 依赖求解、声明类型/形状/存储绑定消解、Derived Type 布局与过程/表达式语义绑定。

## 模块拆分结构

`semantic_solve.py` 作为轻量编排入口，将求解状态与按领域划分的求解子模块组合执行：

| 模块 | 核心职责 |
|---|---|
| [`src/passes/_solve_state.py`](../../src/passes/_solve_state.py) | 定义 `SemanticSolveState` 显式共享上下文，承载作用域索引、求值器与诊断收集器 |
| [`src/passes/_solve_decls.py`](../../src/passes/_solve_decls.py) | 求解 `PARAMETER` SCC 拓扑折叠、变量/哑元/函数结果的类型与形状、SAVE 证据、Cray 指针及存储类别（`LOCAL` / `MODULE` / `COMMON` / `EQUIVALENCE` / `ENTRY_SHARED`） |
| [`src/passes/_solve_tbp.py`](../../src/passes/_solve_tbp.py) | 求解 Derived Type 继承链、组件类型、Type-Bound Procedure（TBP）分派与覆盖关系 |
| [`src/passes/_solve_call.py`](../../src/passes/_solve_call.py) | 消解直接调用、Generic 接口重载匹配、自定义运算符/赋值、过程指针与内建函数目标 |
| [`src/passes/_solve_expr.py`](../../src/passes/_solve_expr.py) | 求解表达式类型与常量传播（联合 `solve_const.py` / `solve_array_const.py`） |
| [`src/passes/_solve_stmts.py`](../../src/passes/_solve_stmts.py) | 求解语句级语义关联、`DATA` 初始化（联合 `solve_data.py`）、`SELECT TYPE` / `ASSOCIATE` 与控制流边界 |

## 关键不变量

1. **`decl_unit` 与作用域隔离**：声明求解必须严格使用该声明所属的 `decl_unit = units_by_scope.get(scope_id)`，不得跨单元复用循环临时变量（例如 `--fno-automatic` 下的 `ENTRY_SHARED` 存储判定）。
2. **守卫分支完备性**：所有类型、形状、角色（`Role`）与存储绑定（`StorageBinding`）均写入 `GuardedValue`，同一符号在不同宏分支下互不污染。
3. **无未定占位**：求解阶段发现无法覆盖的守卫缺口或类型冲突时，立即通过 `DiagnosticCollector` 报告结构化错误码（如 `E_UNBOUND` / `E_STORAGE_CONFLICT`），不在后续阶段静默猜测。

## 下一步

Pass 8 完成后进入 Pass 9（`operation-plan`），参见 [passes-phase3.md](passes-phase3.md)。
