# 架构 — 三层 IR

> 铁律：**三层，三种职责，永不越界。**
> 原文见 `AGENTS.md` "IR Layer Separation"。
> 强制：`pyproject.toml [tool.importlinter]`、`tests/unit/test_layer_imports.py`、
> `tests/unit/test_arch_guards.py`。

---

## 1. 三层是什么

```
dict AST ──[analysis]──▶ HIR ──[lowering]──▶ CppIR ──[emit]──▶ C++ text
   │                      │                    │
   │ Fortran 语法         │ Fortran 语义       │ C++ 语义
   │ (parser 输出)        │ 被显式化            │ (typed nodes)
```

| 层 | 代码位置 | 代表节点 |
|---|---|---|
| dict AST | `src/lexer/` `src/parser/` | `parse.json`，带 `__type__` 判别器 |
| **HIR** | `src/hir/` | `HirUnit` / `HirStmt` / `HirExpr` / `HirSymbol` |
| **CppIR** | `src/cpp_ir/` | `CppTranslationUnit` / `CppFunction` / `CppBinaryOp` / … |
| 文本 | `src/cpp_ir/emitter.py` | `.cpp` / `.h` |

还有一个**跨越三层的作用域**：`src/lowering/`（HIR→CppIR 的翻译）与
`src/abi/`（调用约定/名字修饰/类型映射）。

---

## 2. 每层能做什么 / 绝不能做什么

`AGENTS.md` 的表格（逐字意译）：

| 层 | 能做 | 绝不能 |
|---|---|---|
| `src/passes/` | 分析 AST/HIR，填充 `ctx.*`，编排 lowering | 拼 C++ 语法字符串；直接构造 CppIR 节点 |
| `src/lowering/` | 逐个节点把 HIR→CppIR（一个 Fortran 构造 → 一个 CppIR 构造） | 做分析（call graph、类型推断）；做 CppIR 级优化 |
| `src/cpp_ir/` | 表达 C++ 语义（节点/类型/表达式），发射成文本，分析 CppIR 树 | 含 Fortran 知识；引用 HIR 节点 |

**用一句话记住反向禁止**：
- `cpp_ir` 里**不许出现 `Hir*`**；
- `lowering` 里**不许出现 `ctx.global_symbols` 之外的 HIR 重算**（不代表它可以跳过符号表）；
- `passes` 里**不许出现 `f"f2c::{name}"` 这种拼串**。

---

## 3. 依赖方向（不许反向）

```
src/passes/  ──▶  src/lowering/  ──▶  src/cpp_ir/
```

- `lowering` 可以 import `cpp_ir` 和 `abi`；**反过来不行**；
- `passes` 可以 import `lowering`/`cpp_ir`；**反过来不行**。

这条由 `pyproject.toml [tool.importlinter]` 的 layer contract 声明
（lowering↛passes、cpp_ir↛hir、cpp_ir↛passes、passes↛lowering 除编排者外），
并在 `tests/unit/test_layer_imports.py` 里按文件断言。

---

## 4. "单一语义权威"原则（§8 规则）

`AGENTS.md` "Rules for Any Modification #8" 是本项目最容易违反、也最伤人的一条：

> **唯一的语义权威**是**作用域符号表**（`ctx.global_symbols`，name→attribute，按单元作用域）
> 和 **HIR 本身**。

**禁止**再建一套集合去重新推导符号表已经能回答的事，例如：

- "这个名字在项目里是不是一个 procedure？"（`is_procedure`）
- "这个名字在这个单元里怎么用？"（单元作用域符号上的 `used_as_function` / `used_as_variable`）
- 各种 `_collect_*_var_names` 的二次扫描

这些"侧写集合"是**换了个名字的作用域污染补丁**。lowering 必须从符号表读，
不许从 HIR 重算。

**例外**：真正**关系型/跨单元**的结构（call graph、EQUIVALENCE 组、COMMON 布局、
module-use 映射）属于 `ctx.*`，由专门的 pass 产出，**不放进符号表**。

**强制**：每个 pass 读的 `ctx` 字段必须写进它的 `requires`/`produces`。
`tests/unit/test_pass_dependencies.py` 扫描 `ctx.X`、`ctx_pass.X`、`self._ctx.X`
三种拼写，全量回归里每次跑。

**共享遍历要放 `src/hir/`**：当一个事实要被多个 pass 消费，把它**唯一的遍历**放进
`src/hir/`（例：pre-lowering gate 的单元 PARAMETER 权威是 `src/hir/params.py`），
所有消费者 import 它 —— **绝不在每个 pass 里各写一遍**。

---

## 5. 一个具体例子：为什么不能"顺手重算"

设想你要在 lowering 里判断某个名字是否是 MODULE 里的 procedure。
**错误的做法**：遍历所有 `HirUnit`、收集 `module_proc_map` 之外的名字集合。
**正确的做法**：读 `ctx.module_proc_map` / 符号表 —— 那是 `ModuleUsePass` 已经产出的权威。

错的做法今天可能恰好对（因为这个 case 只有一个 module），
但下一个语料就崩 —— 这正是 `AGENTS.md` §5 反复强调的
"proxy fix passes today and breaks on the next variant"。

---

## 6. 层间数据怎么传

- Phase 1–3 的 pass 之间通过 **`ctx.*`**（见 [`pass-context.md`](pass-context.md)）。
- Phase 4 的 `LowerToCppIRPass` 把 HIR 消费成 **`ctx._cpp_units`**（`List[CppTranslationUnit]`）。
- Phase 6 的 `EmitPass` 把它变成 **`ctx._emitted`**（`{path: {...}}`）。
- **CppIR 节点携带 `SourceSpan`**（原始 Fortran 位置），诊断报 Fortran 行号，
  不是生成的 C++ 行号（不变量 7，见 [`invariants.md`](invariants.md)）。

---

## 7. 别忘了 `src/abi/` 与 `src/runtime/`

- **`src/abi/`**：调用约定、名字修饰、类型映射的**单一来源**。
  - `abi/target.py` 的 `AbiTarget` 是"哪个宏拼这个名字"的唯一权威
    （`proc_symbol` / `module_symbol` / `program_entry_symbol` / `call_symbol` /
    `declared_symbol` / `global_var_symbol`）。
  - **手写 `f"{name}_"` 是禁止的**，一律走 `AbiTarget.mangle()`（不变量 4）。
- **`src/runtime/`**：header-only 的 C++ 运行时（20 个头文件），
  生成的 `.cpp` 通过 `#include "runtime/xxx.h"` 依赖它。
  Fortran→C++ 内建映射表在 `src/intrinsics.py`（`FORTRAN_INTRINSIC_TO_C`，
  运行时名解析 `runtime_name()`）。**不许在 lowering 里硬编码 `f2c::xxx` 字符串**。
  类型/ABI 总表见 [`../reference/runtime-and-abi.md`](../reference/runtime-and-abi.md)。
