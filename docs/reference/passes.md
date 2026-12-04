# 参考 — 16 个 Pass

> **这是速查表**（一屏看完名字与 `requires`/`produces`）。要**逐行级**理解每个 pass 的
> 实现细节与阶段契约，读 [`../kernel/passes-phase1.md`](../kernel/passes-phase1.md)、
> [`../kernel/passes-phase2.md`](../kernel/passes-phase2.md)、
> [`../kernel/passes-phase3.md`](../kernel/passes-phase3.md)、
> [`../kernel/passes-phase4-6.md`](../kernel/passes-phase4-6.md)；
> pass 基础设施契约见 [`../kernel/pass-infrastructure.md`](../kernel/pass-infrastructure.md)。

> 权威定义：`src/passes/pipeline_def.py`（`_PHASE1_PASS_CLASSES` 与 `_PHASE2_PASS_CLASSES`）。
> `requires`/`produces` 由 `tests/unit/test_pass_dependencies.py` 与 `PassPipeline._validate_deps()` 强制校验。
> `req` = 读的 ctx 字段；`prod` = 写的 ctx 字段（含就地修改）。

---

## 表

| Phase | # | 类 | `name` | `req` | `prod` |
|---|:--:|---|---|---|---|
| 1 | 0 | `FortranASTToHIRPass` | `ast-to-hir` | `parse_result` | `abi_target`, `external_module_file_ids`, `mixed_build`, `source_file_flag_ids`, `source_file_paths`, `source_flag_ids_by_path`, `source_program`, `source_programs` |
| 1 | 1 | `SourceValidationPass` | `source-validation` | `source_program`, `source_programs` | `source_validated` |
| 1 | 2 | `ScopeCollectPass` | `scope-collect` | `source_file_paths`, `source_programs`, `source_validated` | `guard_domain`, `mixed_build`, `scopes_collected`, `semantic_builder` |
| 1 | 3 | `DeclarationCollectPass` | `declaration-collect` | `scopes_collected`, `semantic_builder` | `declarations_collected` |
| 1 | 4 | `AssociationClosurePass` | `association-closure` | `declarations_collected`, `semantic_builder` | `associations_closed` |
| 1 | 5 | `ImplicitEntityPass` | `implicit-entity` | `associations_closed`, `declarations_collected`, `semantic_builder` | `implicit_entities_collected` |
| 1 | 6 | `ReferenceInventoryPass` | `reference-inventory` | `implicit_entities_collected`, `semantic_builder` | `reference_inventory` |
| 1 | 7 | `CollectionValidationPass` | `collection-validation` | `associations_closed`, `declarations_collected`, `implicit_entities_collected`, `reference_inventory`, `scopes_collected`, `semantic_builder` | `collection_ready` |
| 2 | 8 | `SemanticSolvePass` | `semantic-solve` | `collection_ready`, `semantic_builder` | `solved_program` |
| 2 | 9 | `OperationPlanPass` | `operation-plan` | `abi_target`, `semantic_builder`, `solved_program` | `call_plan_store`, `operation_plan_index`, `planned_program`, `write_plan_index` |
| 2 | 10 | `StorageLifecyclePlanPass` | `storage-lifecycle-plan` | `planned_program`, `semantic_builder` | `storage_lifecycle_ready` |
| 2 | 11 | `NameExportPlanPass` | `name-export-plan` | `abi_target`, `semantic_builder`, `storage_lifecycle_ready` | `export_ready` |
| 2 | 12 | `SemanticSealPass` | `semantic-seal` | `export_ready`, `semantic_builder` | `bound_program` |
| 2 | 13 | `BoundValidationPass` | `bound-validation` | `bound_program`, `guard_domain`, `semantic_builder` | `bound_validated` |
| 2 | 14 | `BoundLoweringPass` | `bound-lowering` | `abi_target`, `bound_program`, `bound_validated` | `_common_blocks`, `_cpp_units`, `_shared_headers`, `cpp_program` |
| 2 | 15 | `EmitPass` | `emit` | `_cpp_units`, `mixed_build` | `_emitted` |

---

## 按职责快速索引

| 想在代码里找…… | 看哪个 pass |
|---|---|
| `SourceProgram` 解码与外部模块发现 | `ast-to-hir` (`src/passes/ast_to_hir.py`) |
| `SourceProgram` 结构与溯源校验 | `source-validation` (`src/passes/source_validation.py`) |
| 条件域（`GuardArena`）与作用域收集 | `scope-collect` (`src/passes/scope_collect.py`) |
| 显式声明、COMMON/EQUIVALENCE/接口收集 | `declaration-collect` (`src/passes/declaration_collect.py`) |
| 模块 DAG、USE/host/COMMON 关联闭包 | `association-closure` (`src/passes/association_closure.py`) |
| 隐式标量实体合成 | `implicit-entity` (`src/passes/implicit_entity.py`) |
| 引用点盘点 | `reference-inventory` (`src/passes/reference_inventory.py`) |
| AST purge 前收集完整性门控 | `collection-validation` (`src/passes/collection_validation.py`) |
| `PARAMETER` SCC、guarded 类型、常量折叠、引用求解 | `semantic-solve` (`src/passes/semantic_solve.py`) |
| `AccessPlan`、`CallPlan`、`IOPlan` 构建 | `operation-plan` (`src/passes/operation_plan.py`) |
| `TypeLayout`、`StoragePlan`、`LifecyclePlan`、DATA 展开 | `storage-lifecycle-plan` (`src/passes/storage_lifecycle_plan.py`) |
| ABI C++ 名字分配、`ExportPlan`、`BoundNode` | `name-export-plan` (`src/passes/name_export_plan.py`) |
| `SemanticBuilder` → 不可变 `BoundProgram` | `semantic-seal` (`src/passes/semantic_seal.py`) |
| `BoundProgram` 密封后校验与隔离门控 | `bound-validation` (`src/passes/bound_validation.py`) |
| `BoundProgram` → `CppTranslationUnit` | `bound-lowering` (`src/passes/bound_lowering.py`) |
| `CppIR` → `.cpp`/`.h` 文本 | `emit` (`src/passes/emit_pass.py`) |

---

## 顺序约束速查

1. `collection-validation`（index 7）是 Phase 1 最后一个 pass；运行结束后 `PassPipeline` 以 `purge_ast_after_n_passes = 8` 释放 `source_program` / `source_programs`（`src/passes/pipeline_def.py:31`）。
2. `association-closure` 在 `declaration-collect` 之后、`implicit-entity` 之前。
3. `operation-plan` 在 `semantic-solve` 之后（消费 `solved_program`）。
4. `storage-lifecycle-plan` 在 `operation-plan` 之后、`name-export-plan` 之前。
5. `semantic-seal` 必须在所有收集/求解/规划 pass 之后、`bound-validation` 与 `bound-lowering` 之前。
6. `bound-lowering` 在 `bound-validation` 之后，且只通过 `BoundContext` 与 `src/lowering/bound_*.py` 消费不可变 `BoundProgram`。

出处：`src/passes/pipeline_def.py:28-57`。
