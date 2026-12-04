# 编译器内核章（`src/`）— 索引

> 本目录是**逐行级详细设计文档**：把一个 `.f`/`.f90` 变成 `.cpp`/`.h` 的每一层，
> 按代码逐字段、逐分支、逐表列出。读者读完应能照文档重放该层全部功能。
>
> 概念/方法论（为什么这样分层、不变量靠什么强制）在
> [`../architecture/`](../architecture/)；EDD/TDD 引擎在 [`../engine/`](../engine/)；
> 语料层在 [`../pdd/`](../pdd/)。

## 阅读顺序（数据流）

```
.f/.f90
  │ ① lexer        词法：token 流
  │ ② parser       语法：guarded parser / SourceProgram (parse.json)
  │ ③ passes 0..15 分析+规划+密封+降级+发射（2 个 Phase，16 个 pass）
  │ ④ lowering     BoundProgram → CppIR（src/lowering/bound_*.py）
  │ ⑤ cpp_ir/emitter  CppIR → C++ 文本
  ▼
.cpp/.h  ──#include──▶ runtime/ 头文件（header-only C++ 运行时）
```

## 章节

| 文件 | 层 | 内容 |
|---|---|---|
| [`lexer.md`](lexer.md) | ① | fixed/free 两格式、`Token`/`TokenKind`、字面量、Hollerith/BOZ、续行、三张硬编码表 |
| [`parser.md`](parser.md) | ② | 公共入口、`NodeType` 全 54 值、全部 AST dataclass 逐字段、优先级表、分派表、语句解析算法 |
| [`hir.md`](hir.md) | ③ | Branch-aware HIR：`SourceProgram`、`GuardArena`、`SemanticBuilder`、`BoundProgram` 与计划模型 |
| [`symbols-and-types.md`](symbols-and-types.md) | ③ | 符号/实体模型、类型映射全表、kind 默认、ABI 名字修饰规则、`intrinsics.py` 表 |
| [`pass-infrastructure.md`](pass-infrastructure.md) | ③ | `Pass`/`PassContext`/`PassResult`/`PassPipeline` 逐字段、依赖校验与拓扑序、AST purge |
| [`passes-phase1.md`](passes-phase1.md) | ③ | Phase 1（8 pass，源码解码与语义收集）：`ast-to-hir` 到 `collection-validation` |
| [`passes-phase2.md`](passes-phase2.md) | ③ | Phase 2 前半（4 pass，语义求解与规划）：`semantic-solve` 到 `name-export-plan` |
| [`passes-phase3.md`](passes-phase3.md) | ③ | Phase 2 密封与校验（2 pass）：`semantic-seal` 与 `bound-validation` |
| [`passes-phase4-6.md`](passes-phase4-6.md) | ③ | Phase 2 降级与发射（2 pass）：`bound-lowering` 与 `emit` |
| [`lowering.md`](lowering.md) | ④ | lowering 逐域（`bound_unit`/`bound_proc`/`bound_stmt`/`bound_expr`/`bound_call`/`bound_array`/`bound_guards`/`bound_final`/`bound_omp`） |
| [`cpp-ir.md`](cpp-ir.md) | ⑤ | CppIR 全部节点类、类型系统、`emitter` 逐函数、`transform`、`validation` |
| [`abi.md`](abi.md) | ⑤ | `AbiTarget`、调用约定、参数包装、名字修饰（Python 侧 + C++ 侧对照） |
| [`runtime.md`](runtime.md) | runtime | header-only 运行时的类型别名、`fortran_string`/数组家族/`intrinsics`/I/O 栈的 API 清单 |
| [`pipeline-steps.md`](pipeline-steps.md) | 框架 | S1–S7 步骤脚本、调度器 `src/pipeline.py`、产物文件清单、`compile_commands` |

## 权威入口

| 想要 | 权威代码 |
|---|---|
| pass 顺序与 Phase 分组 | `src/passes/pipeline_def.py`（`_PHASE1_PASS_CLASSES` / `_PHASE2_PASS_CLASSES`） |
| PassContext 的 ctx 字段 | `src/passes/infrastructure.py`（`PassContext`） |
| AST 节点与 NodeType | `src/ast_nodes.py` + `src/parser/parser.py` |
| HIR 节点与语义/绑定模型 | `src/hir/source_model.py` + `src/hir/semantic_builder.py` + `src/hir/bound_program.py` |
| 类型映射 | `src/type_mapping.py` |
| Fortran→C++ 内建映射 | `src/intrinsics.py`（`FORTRAN_INTRINSIC_TO_C`） |
| 名字修饰 | `src/abi/target.py`（`AbiTarget.mangle`） + `src/runtime/abi_mangle.h` |
| 运行时类型别名 | `src/runtime/common.h` |
