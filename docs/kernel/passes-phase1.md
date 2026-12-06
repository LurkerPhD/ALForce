# Pass 管线 Phase 1：源码解码与语义收集（Pass 0–7）

规范的 16 个 Pass 统一注册在 [`src/passes/pipeline_def.py`](../../src/passes/pipeline_def.py) 的 `create_full_pipeline()` 中。其中前 8 个 Pass（Pass 0–7，`_PHASE1_PASS_CLASSES`）负责把解析得到的 `SourceProgram` 载荷解码为分支守卫感知（branch-aware）的声明、作用域与引用清单，并在 Pass 7 结束后通过 `purge_ast_after_n_passes = 8` 释放原始 AST 内存。

## Pass 0–7 一览

| 序号 | Pass 名称 | 实现模块 | 核心职责 |
|---:|---|---|---|
| 0 | `ast-to-hir` | [`src/passes/ast_to_hir.py`](../../src/passes/ast_to_hir.py) | 解码 `SourceProgram` 载荷并注册初始程序单元与预处理器分支守卫 |
| 1 | `source-validation` | [`src/passes/source_validation.py`](../../src/passes/source_validation.py) | 校验解码后的 `SourceProgram` 结构与来源元数据（`OriginID` / `GuardID`）完整性 |
| 2 | `scope-collect` | [`src/passes/scope_collect.py`](../../src/passes/scope_collect.py) | 合并守卫域，收集 `PROGRAM` / `MODULE` / `SUBMODULE` / 过程 / `BLOCK` / `INTERFACE` 作用域 |
| 3 | `declaration-collect` | [`src/passes/declaration_collect.py`](../../src/passes/declaration_collect.py) | 按守卫分支收集显式变量、常量、Derived Type、过程、TBP、NAMELIST 与属性声明 |
| 4 | `association-closure` | [`src/passes/association_closure.py`](../../src/passes/association_closure.py) | 闭合 `USE`（含 `ONLY`/`=>` 重命名）、宿主关联（Host Association）与 `COMMON`/`EQUIVALENCE` 关联 |
| 5 | `implicit-entity` | [`src/passes/implicit_entity.py`](../../src/passes/implicit_entity.py) | 在未启用 `IMPLICIT NONE` 的作用域中为未声明引用合成隐式标量实体，并解析 `IMPLICIT` 规则 |
| 6 | `reference-inventory` | [`src/passes/reference_inventory.py`](../../src/passes/reference_inventory.py) | 建立全单元标识符引用清单（变量读写、过程调用、I/O 对象与表达式引用站点） |
| 7 | `collection-validation` | [`src/passes/collection_validation.py`](../../src/passes/collection_validation.py) | 在 AST 释放前校验 Phase 1 收集结果完备性（作用域、声明覆盖与引用归属） |

## 分支守卫与内存模型

- **单一守卫域（`GuardArena`）**：同一文件在不同 `#ifdef` / `#if` 分支下的声明会携带各自独立的 `GuardID` 进入 `SemanticBuilder`，不互相覆盖，后续求解与降级按 `GuardedValue` 保留所有可满足分支。
- **AST 内存回收（`purge_ast_after_n_passes = 8`）**：Pass 7（`collection-validation`）确认收集完备后，管线释放前端解析 AST，Phase 2（Pass 8–15）仅操作轻量不可变的 HIR/SemanticBuilder 实体与记录。

## 后续阶段

Phase 1 完成后进入 Phase 2（Pass 8–15），参见：
- [passes-phase2.md](passes-phase2.md)（Pass 8 `semantic-solve`）
- [passes-phase3.md](passes-phase3.md)（Pass 9 `operation-plan`）
- [passes-phase4-6.md](passes-phase4-6.md)（Pass 10–15 规划、密封、校验与降级输出）
