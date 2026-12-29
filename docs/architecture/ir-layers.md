# 架构 — 三层 IR

> 铁律：**三层，三种职责，永不越界。**
> 原文见 `AGENTS.md` "IR Layer Separation"。
> 强制：`pyproject.toml [tool.importlinter]`、`tests/unit/test_layer_imports.py`、
> `tests/unit/test_arch_guards.py`。

---

## 1. IR 演进链与 `.f2cmod` 接口缓存

```mermaid
flowchart LR
    SP["SourceProgram\n冻结源码语法 + GuardArena 条件事件\n(parser/ + hir/source_model.py)"]
    SB["SemanticBuilder\n唯一可变语义工作区\n(hir/semantic_builder.py)"]
    BP["BoundProgram\n不可变、按 ID 寻址的已绑定语义 IR\n(hir/bound_program.py)"]
    CIR["CppTranslationUnit (CppIR)\n纯 C++17 类型/语句/表达式 IR\n(cpp_ir/nodes.py + validation.py)"]
    CPP["C++17 源码产物\n.cpp / .h / common_blocks.{h,cpp}\n(cpp_ir/emitter.py)"]
    MOD[".f2cmod 接口缓存\n剥离执行体 + zlib 压缩 v3\n(hir/f2cmod.py)"]

    SP -->|"Phase 1: Pass 0-7 收集\n(Pass 7 后 AST Purge 清空)"| SB
    SB -->|"Phase 2A: Pass 8-12\nSCC 求解 / Plan 构建 / validate_and_seal"| BP
    BP -->|"Pass 13 封印校验 -> Pass 14 Lowering\nEmissionContext + _call_slot"| CIR
    CIR -->|"validate_translation_unit -> Pass 15 EmitPass"| CPP
    BP -.->|"Pass 12 写出 semantic_verified"| MOD
    MOD -.->|"跨批次 / 跨文件 Pass 0 加载"| SP
```

| 层 | 代码位置 | 代表节点 |
|---|---|---|
| 源码 / AST | `src/lexer/` `src/parser/` | `parse.json` / guarded parser 输出 |
| **HIR (`SourceProgram` → `BoundProgram`)** | `src/hir/` | `SourceProgram`、`GuardArena`、`SemanticBuilder`、`BoundProgram`、`BoundNode` |
| **CppIR** | `src/cpp_ir/` | `CppTranslationUnit` / `CppFunction` / `CppBinaryOp` / … |
| 文本 | `src/cpp_ir/emitter.py` | `.cpp` / `.h` |

还有一个**跨越三层的作用域**：`src/lowering/`（HIR→CppIR 的翻译）与
`src/abi/`（调用约定/名字修饰/类型映射）。

---

## 2. 每层能做什么 / 绝不能做什么

`AGENTS.md` 的表格（逐字意译）：

| 层 | 能做 | 绝不能 |
|---|---|---|
| `src/passes/` | 分析 `SourceProgram` / `SemanticBuilder`，填充 `ctx.*`，执行 `SemanticSealPass` 并编排 lowering | 拼 C++ 语法字符串；直接构造 CppIR 节点 |
| `src/lowering/` | 通过 `BoundContext` 只读消费不可变 `BoundProgram`，逐个计划/节点降级为 CppIR | 持有 `SemanticBuilder` 或重新做名称解析/类型推断；做 CppIR 级优化 |
| `src/cpp_ir/` | 表达 C++ 语义（节点/类型/表达式），发射成文本，分析 CppIR 树 | 含 Fortran 知识；引用 HIR 节点 |

**用一句话记住反向禁止**：
- `cpp_ir` 里**不许出现 HIR 节点或 Fortran 名称查找**；
- `lowering`（`src/lowering/bound_*.py`）**只能通过 `BoundProgram` 与 `BoundContext` 读取已密封计划**，不许回查 `SemanticBuilder`；
- `passes` 里**不许出现 `f"f2c::{name}"` 这种拼串**。

---

## 3. 层间单向依赖约束（`import-linter` 6 条机械契约）

`pyproject.toml`（`[tool.importlinter]` L142–203）在**传递级别**机械强制 6 条依赖契约，配合 `tests/unit/test_layer_imports.py` 按文件双保险门禁：

```mermaid
flowchart TB
    STEPS["alforce.steps\n外层 7 步流水线外壳"]
    PASSES["alforce.passes\n16-Pass 语义与编排核心"]
    HIR["alforce.hir\nSourceProgram / SemanticBuilder / BoundProgram / f2cmod"]
    LOWER["alforce.lowering\nEmissionContext / bound_* / _call_slot*"]
    CPPIR["alforce.cpp_ir\nCppIR 节点 / validation / 无状态 emitter"]
    ABI["alforce.abi\nAbiTarget / calling / mangle / gfortran_vtab"]

    STEPS --> PASSES
    PASSES --> HIR
    PASSES --> ABI
    PASSES -->|"契约4 仅 2 条精确豁免边:\nbound_lowering -> bound_context / bound_unit"| LOWER
    PASSES -->|"契约5 仅 3 条直接豁免边:\nbound_lowering,emit_pass -> emitter\ninfrastructure -> nodes"| CPPIR
    LOWER --> HIR
    LOWER --> CPPIR
    LOWER --> ABI
    CPPIR --> ABI

    LOWER -.->|"X 契约1: lowering 禁止导入 passes"| PASSES
    CPPIR -.->|"X 契约2: cpp_ir 禁止导入 hir"| HIR
    CPPIR -.->|"X 契约3: cpp_ir 禁止导入 passes"| PASSES
    PASSES -.->|"X 契约6: passes 禁止导入 steps"| STEPS
```

| 契约 | 源模块 | 禁止目标 | 精确豁免边 |
| :-: | --- | --- | --- |
| 1 | `alforce.lowering` | `alforce.passes` | 无（强制只经 `EmissionContext` / `BoundProgram` 交互） |
| 2 | `alforce.cpp_ir` | `alforce.hir` | 无（CppIR 零 Fortran 语义） |
| 3 | `alforce.cpp_ir` | `alforce.passes` | 无（Emitter 保持无状态纯渲染） |
| 4 | `alforce.passes` | `alforce.lowering` | `bound_lowering -> bound_context`, `bound_lowering -> bound_unit` |
| 5 | `alforce.passes` | `alforce.cpp_ir` | `bound_lowering -> emitter`, `emit_pass -> emitter`, `infrastructure -> nodes`（允许间接导入） |
| 6 | `alforce.passes` | `alforce.steps` | 无（内核与 CLI/步骤脚本解耦） |

---

## 4. "单一语义权威"原则（§8 规则）

`AGENTS.md` "Rules for Any Modification #8" 是本项目最容易违反、也最伤人的一条：

> **唯一的语义权威**是 `SemanticBuilder`（分析与规划期）及其密封后的不可变产物
> **`BoundProgram`**（lowering 期），全部实体、类型、访问计划、调用计划、存储与导出计划
> 都按结构 ID 索引。

**禁止**在 lowering 中绕过 `BoundProgram` 重新推导语义事实，例如：

- 重建名称查找表或重新推导隐式类型/外部过程归属；
- 在 lowering 阶段修改或修补上游语义事实（一旦发现上游事实有误，应在对应 pass 修复，参见 [`branch-aware-hir.md`](branch-aware-hir.md)）。

**强制**：每个 pass 读的 `ctx` 字段必须写进它的 `requires`/`produces`。
`tests/unit/test_pass_dependencies.py` 扫描 `ctx.X`、`ctx_pass.X`、`self._ctx.X`
三种拼写，全量回归里每次跑。

**共享语义契约放 `src/hir/`**：如 `GuardArena`（`src/hir/guards.py`）、
`SemanticValues`（`src/hir/semantic_values.py`）、`SemanticPlans`（`src/hir/semantic_plans.py`）与
`BoundProgram`（`src/hir/bound_program.py`），分析与 lowering 共同消费同一份不可变计划，
**绝不在多个 pass 或 lowering 里各写一套**。

---

## 5. 层间数据怎么传

- Phase 1 与 Phase 2 密封前的 pass 之间通过 **`ctx.*`**（`semantic_builder`、`guard_domain`、`solved_program`、`planned_program` 等，见 [`pass-context.md`](pass-context.md)）。
- `SemanticSealPass`（#12）产出不可变的 **`ctx.bound_program`**（`BoundProgram`），`BoundValidationPass`（#13）门控校验。
- `BoundLoweringPass`（#14）通过 `BoundContext` 调用 `src/lowering/bound_*.py` 产出 **`ctx._cpp_units`**（`List[CppTranslationUnit]`）。
- `EmitPass`（#15）把 `ctx._cpp_units` 变成 **`ctx._emitted`**（`{path: {...}}`）。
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
