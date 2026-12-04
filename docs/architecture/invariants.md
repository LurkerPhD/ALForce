# 架构 — 编译器不变量

> 原文：`AGENTS.md` "Compiler Invariants (must never violate)"。
> **不变量不是许愿** —— 每条都由**结构**（内存销毁）、**接口**（单一访问器）
> 或**运行期失败**（读被销毁的状态就崩）强制。
> 修 bug 时**绝不**用"放宽不变量"的方式避开症状。

---

## 概览

| # | 不变量 | 强制手段 |
|---|---|---|
| 1 | 单一数据源 | AST 结构销毁 + `input_data=None` |
| 2 | ABI 一致 | `src/abi/` + `src/type_mapping.py` 是唯一改点 |
| 3 | 内存布局一致 | gap test 证明编译器对等 |
| 4 | 名字解析与修饰 | 一律 `AbiTarget.mangle()`，禁止手拼 |
| 5 | 隐式类型确定性 | 首字母规则；同 scope 同名同型 |
| 6 | 副作用可见性 | SAVE/static 提到静态存储，绝不栈上 |
| 7 | 源码往返 | CppIR 节点带 `SourceSpan` |
| 8 | 类型与符号一致 | 密封前求解 + `CollectionValidationPass` / `BoundValidationPass` 门控 |

---

## 1. 单一数据源（Single source of truth）

**内容**：每一层只有一个权威表示。AST→HIR bridge 之后原始 dict AST 被销毁；
绝不恢复它，也绝不在 Phase 1 之后读 `input_data`。
**绝不**从 HIR 重新推导符号表已经能回答的事（`AGENTS.md` "Rules #8"，
见 [`ir-layers.md`](ir-layers.md) §4）。

**强制**：`create_full_pipeline()` 设 `purge_ast_after_n_passes = 8`
（`src/passes/pipeline_def.py:31`）；purge 后 `data` 变 `None`
（`src/passes/infrastructure.py:320-325`）；`test_only_ast_to_hir_reads_input_data`
扫源码不许别的 pass 读 `input_data`。

---

## 2. ABI 一致（ABI consistency）

**内容**：生成的 C++ 必须在机器层与 Fortran 调用方二进制兼容
（Fortran 按引用传参，所以 `int` 实参变成 `int*`）。
**绝不**在 `src/abi/` + `src/type_mapping.py` 之外改参数传递、名字修饰或类型映射。

**强制**：所有名字走 `AbiTarget.proc_symbol/module_symbol/declared_symbol/...`
（`src/abi/target.py:403-495`）；类型映射在 `src/type_mapping.py`。
`src/abi/mangle.py:1-18` 是薄壳，新代码直接用 `AbiTarget`。

---

## 3. 内存布局一致（Memory-layout consistency）

**内容**：COMMON/EQUIVALENCE 成员的**偏移、padding、对齐**，以及**列主序**数组索引，
必须与 C++ **逐字节**一致（gfortran 与 ifort 的布局不同）。
**绝不**在没有 gap test 证明编译器对等的前提下改 COMMON 布局或 EQUIVALENCE 锚点数学。

**历史事故**：`equiv_common_anchor_overflow` 是一个**一字节**的锚点 bug
（`AGENTS.md` 不变量 3 的注脚）。

---

## 4. 名字解析与修饰（Name resolution & mangling）

**内容**：每个 Fortran 符号映射到**恰好一个**合法 C++ 标识符
（大小写不敏感、去空格、C++ 关键字/宏转义）。
**绝不**在 lowering 里手拼 `f"{name}_"`；一律走 `AbiTarget.mangle()`。

**强制**：`src/abi/target.py:394-506`：
- `mangle()`：gfortran 风格 lowercase + `_`；
- `safe_ident()`：C++ 关键字与 **C 标准库全局函数名**（`CLIB_GLOBAL_FUNCTION_NAMES`）冲突时加 `_`。

> 为什么把 C 库函数名也算进去：`<cstdio>` 的 `remove`/`rename`、
> `<cstring>` 的 `strlen` 等都是**全局作用域**名字，生成的 `strlen` 变量会静默解析到它们。
> `src/abi/target.py:43-70` 的注释说这组名字是用**编译探针**对着本机 include 链核出来的。

---

## 5. 隐式类型确定性（Implicit typing determinism）

**内容**：没有 `IMPLICIT NONE` 时，类型遵循标准的**首字母规则**；
**同一个名字在一个作用域里解析到同一个类型**。
**绝不**让隐式类型比该规则更"上下文相关"。

**强制**：`ImplicitEntityPass`（Phase 1，index 5）在非 `IMPLICIT NONE` 的 guard 域上合成隐式标量实体。
它必须在 `AssociationClosurePass`（index 4）和 `DeclarationCollectPass`（index 3）之后运行。

---

## 6. 副作用可见性（Side-effect visibility）

**内容**：`SAVE`/static 与按引用传递的状态必须**提到静态存储**，绝不放栈上。
**绝不**重排会改共享内存的调用。

**历史事故**：`gap_equiv_static_retention` 是一个 **stack-vs-static** bug
（`AGENTS.md` 不变量 6 的注脚）。
相关的还有 `AGENTS.md` 讨论过的 "DATA 赋 SAVE 给整个 EQUIVALENCE 组"。

---

## 7. 源码往返（Source round-trip）

**内容**：CppIR 节点带**原始 Fortran `SourceSpan`**；诊断报 Fortran 位置，
不是生成的 C++ 行号。

**强制**：`src/diagnostics.py` 的 `SourceLocation`；CppIR 节点构造携带 span；
`--source-map` 时生成 `#line` 指令（`src/pipeline.py:296-297`）。

---

## 8. 类型与符号一致（Type & symbol consistency）

**内容**：每个表达式、引用和计划在被 lowering 消费前都已在 `SemanticBuilder` 中求解并密封为 `BoundProgram`；
每个被引用的名字都绑定到唯一实体或明确诊断。
**绝不**为未解析的引用加静默默认值，也不得在 lowering 中绕过 `BoundProgram` 重做解析。

**强制**：`CollectionValidationPass`（index 7）门控 Phase 1 收集完整性，
`BoundValidationPass`（`src/passes/bound_validation.py`，index 13）在 `BoundLoweringPass` 前
校验已密封的 `BoundProgram` 与密封后隔离约束。

---

## Enforcement discipline（强制纪律）

`AGENTS.md` 的原话：

> **靠约定维持的不变量根本没被维持。**

优先级（从强到弱）：

1. **结构性销毁**（AST purge）；
2. **每表示一个访问器**（如 `AbiTarget` 是名字的唯一入口）；
3. **运行期对已销毁/陈旧状态失败**（pass 回归了要 loud fail，不是静默读旧数据）。

**诊断错误是致命的**：`src/cpp_ir/validation.py` 的校验返回诊断列表；调用方（`BoundLoweringPass`）
决定是否把这一步标记为失败，**非法 IR 停止管线**，不是警告。

---

## 修 bug 时怎么用这几条

- 症状出现在生成码 → 先问"这是哪条不变量的违反"，再问"语义权威在哪一层"
  （见 [`ir-layers.md`](ir-layers.md) §4）。
- **不要**为通过一个测试而放宽某条不变量。参考 `AGENTS.md` §5 的
  a42a8 COMMON 成员序 worked example：把一个 proxy 修复（按 merged layout 排序）
  当成根因，下一个变体（类型声明在 COMMON 语句之前）又崩 ——
  权威是**单元自己的 COMMON 语句**（HIR），不是 merged layout。
