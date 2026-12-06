# Pass 管线 Phase 4–6：规划、密封、验证与降级输出（Pass 10–15）

[`src/passes/pipeline_def.py`](../../src/passes/pipeline_def.py) 中 `_PHASE2_PASS_CLASSES` 的后半段（Pass 10–15）完成存储布局、ABI 名称导出、不可变密封、`BoundProgram` 契约验证，并将结果降级为 CppIR 后发射 C++17 源码。

## Pass 10–15 一览

| 序号 | Pass 名称 | 实现模块 | 核心职责 |
|---:|---|---|---|
| 10 | `storage-lifecycle-plan` | [`src/passes/storage_lifecycle_plan.py`](../../src/passes/storage_lifecycle_plan.py) | 计算标量与 Derived Type 的 `TypeLayout`、`StoragePlan`（`LOCAL`/`MODULE`/`COMMON`/`EQUIVALENCE`/`ENTRY_SHARED`/`CRAY_POINTEE`）及 `LifecyclePlan`（生命周期与终结动作） |
| 11 | `name-export-plan` | [`src/passes/name_export_plan.py`](../../src/passes/name_export_plan.py) | 分配 C++ ABI 符号名（联合 `src/abi/`）、`ExportPlan`、`.f2cmod` 模块导出索引及 `BoundNode` 绑定视图 |
| 12 | `semantic-seal` | [`src/passes/semantic_seal.py`](../../src/passes/semantic_seal.py) | 将 `SemanticBuilder` 密封为只读不可变的 `BoundProgram`，锁定所有实体、计划与守卫域 |
| 13 | `bound-validation` | [`src/passes/bound_validation.py`](../../src/passes/bound_validation.py) | 校验密封后的 `BoundProgram` 完整性（所有 `EntityID`/`TypeID`/`StorageID`/`PlanID` 引用闭合、无孤立或未密封记录；失败则报 `E_BOUND`） |
| 14 | `bound-lowering` | [`src/passes/bound_lowering.py`](../../src/passes/bound_lowering.py) | 唯一调度 `src/lowering/` 的桥接 Pass，将 `BoundProgram` 降级为 `CppTranslationUnit` |
| 15 | `emit` | [`src/passes/emit_pass.py`](../../src/passes/emit_pass.py) | 调用 `src/cpp_ir/emitter.py` 将 `CppTranslationUnit` 渲染为 `.cpp` / `.h` 文本 |

## 架构隔离不变量（`import-linter` 强约束）

- `passes` 不得直接导入 `lowering`（除编排桥接 Pass 14 `bound_lowering.py`）。
- `passes` 不得直接导入 `cpp_ir`（除 `emit_pass.py`、`bound_lowering.py` 与 `infrastructure.py`）。
- `cpp_ir` 不得导入 `passes` 或 `hir`（保证 CppIR 与发射器纯 C++17 语义、无 Fortran 状态耦合）。

相关文档：[lowering.md](lowering.md)、[cpp-ir.md](cpp-ir.md)、[abi.md](abi.md)。
