# 架构 — Pass 管线

> **本文件是概念图**（Phase 划分与各 pass 职责）。要**逐行级**看每个 pass 的
> 算法/字段/顺序约束，读 [`../kernel/passes-phase1.md`](../kernel/passes-phase1.md)、
> [`../kernel/passes-phase2.md`](../kernel/passes-phase2.md)、
> [`../kernel/passes-phase3.md`](../kernel/passes-phase3.md)、
> [`../kernel/passes-phase4-6.md`](../kernel/passes-phase4-6.md)。

> 权威定义：`src/passes/pipeline_def.py`（自称 `"SINGLE SOURCE OF TRUTH"`）。
> 本文件逐 Phase 列出 16 个 pass 的唯一职责与依赖。
> 完整的 `requires`/`produces` 表见 [`../reference/passes.md`](../reference/passes.md)。

---

## 1. 总览（7 步外层流水线 + 16-Pass 管线 + Fallback 隔离旁路）

```mermaid
flowchart LR
    SRC["Fortran 源码 / compile_commands.json"] --> S1["1. Discover\nstep1_discover.py\n多 ABI 分片 + Kahn 拓扑分批"]
    S1 --> S2["2. Survey\nstep_survey.py\n正则预扫 -> survey.json"]
    S2 --> S3["3. Preproc\nstep2_preproc.py\nSourceEventBundle + TokenDAG"]
    S3 --> S4["4. Parse\nstep3_parse.py\nFortranLexer/Parser + GuardArena"]

    S4 -.->|"单文件解析失败"| FB1["5. Fallback (解析旁路)\nstep_fallback.py\n查 survey.json 产出占位 .h/.cpp"]
    S4 -->|"SourceProgram 内存直传"| P1

    subgraph CORE["6. Transpile 核心管线 (step6_transpile.py · fail_fast=False)"]
        direction LR
        P1["Phase 1: Pass 0-7 (8 Pass)\n解码 / 校验 / 作用域 / 声明\n关联闭包 / 隐式 / 引用 / 收集校验"]
        PURGE["AST Purge 分水岭\npurge_ast_after_n_passes = 8\n清空 SourceProgram"]
        P2["Phase 2A: Pass 8-11\nSemanticSolve / OperationPlan\nStorageLifecycle / NameExport"]
        SEAL["Pass 12-13: 不可变封印\nSemanticSeal (excluded_files)\n+ BoundValidation 禁旧 AST"]
        LOW["Pass 14: BoundLowering\nEmissionContext + _call_slot\n+ validate_translation_unit"]
        EMIT["Pass 15: EmitPass\ncpp_ir/emitter.py 无状态渲染\n会话级 F2C_MIXED_BUILD"]
        P1 --> PURGE --> P2 --> SEAL --> LOW --> EMIT
    end

    SEAL -.->|"semantic_verified\n剥离执行体"| F2CMOD[".f2cmod 跨文件接口缓存\nhir/f2cmod.py (zlib v3)"]
    F2CMOD -.->|"跨批/跨文件加载"| P1

    SEAL -.->|"单文件 H007/H008/E040/E012\n或 Seal 剔除"| FB2["_write_fallback_headers\n仅产出占位 .h (不写伪正确 .cpp)\n不阻断同批次健康文件"]
    LOW -.->|"单单元 CppIR 校验失败"| FB2

    EMIT --> OUT["C++17 产物 (.cpp/.h/.map.json)\ncommon_blocks.{h,cpp} + runtime/*.h"]
    OUT --> S7["7. Package\nstep7_package.py -> f2c_report.json"]
```

入口：`create_full_pipeline()` (`src/alforce/passes/pipeline_def.py:28-32`) 返回一个
`PassPipeline`（含 14 个语义分析 Pass 0–13 与 2 个后端 Pass 14–15，共 16 Pass），并设置 `purge_ast_after_n_passes = 8`。

调度：`src/alforce/steps/step6_transpile.py`（transpile 这一步，采用 `fail_fast=False` 配合单文件失败隔离旁路）。

| Phase | 列表 | 数量 |
| ----- | ---- | ---- |
| 1 | `_PHASE1_PASS_CLASSES` (`pipeline_def.py:36-45`) | **8** |
| 2 | `_PHASE2_PASS_CLASSES` (`pipeline_def.py:48-57`) | **8** |
| | **合计** | **16** |

---

## 2. Phase 1 — 源码解码与语义收集（8 pass）

`src/passes/pipeline_def.py:36-45`。**这是唯一允许消费原始 `parse_result` / `SourceProgram` 的 Phase**。

| # | pass 类 (`name`) | 模块 | 职责 |
| - | ---------------- | ---- | ---- |
| 0 | `FortranASTToHIRPass` (`ast-to-hir`) | `src/passes/ast_to_hir.py` | 解码 `SourceProgram` 载荷（或从 `parse_result` 构造），发现外部模块与文件编译标志，初始化 `abi_target` |
| 1 | `SourceValidationPass` (`source-validation`) | `src/passes/source_validation.py` | 校验已解码 `SourceProgram` 的结构与宏/源码溯源（provenance）契约 |
| 2 | `ScopeCollectPass` (`scope-collect`) | `src/passes/scope_collect.py` | 合并源条件域（`GuardArena` / `guard_domain`），收集程序单元作用域并创建 `SemanticBuilder` |
| 3 | `DeclarationCollectPass` (`declaration-collect`) | `src/passes/declaration_collect.py` | 收集显式声明、类型规格、属性、COMMON/EQUIVALENCE 与接口声明 |
| 4 | `AssociationClosurePass` (`association-closure`) | `src/passes/association_closure.py` | 计算模块 DAG、可见性、USE/host/COMMON 关联闭包与内部过程 SCC |
| 5 | `ImplicitEntityPass` (`implicit-entity`) | `src/passes/implicit_entity.py` | 在非 `IMPLICIT NONE` 的 guard 域上合成隐式标量实体 |
| 6 | `ReferenceInventoryPass` (`reference-inventory`) | `src/passes/reference_inventory.py` | 盘点声明树与执行树中的所有标识符引用点 |
| 7 | `CollectionValidationPass` (`collection-validation`) | `src/passes/collection_validation.py` | 在销毁 `SourceProgram` 前门控校验 Phase 1 收集完整性 |

**Phase 1 结束即销毁输入**：`create_full_pipeline()` 设
`purge_ast_after_n_passes = 8`，第 8 个 pass（index 7，`collection-validation`）之后
`PassPipeline._maybe_purge_ast` 调用 `ctx._purge_ast_after_hir_conversion()`
把 `ctx.source_program`、`ctx.source_programs`、`_live_source_programs`、
`_prevalidated_source_programs` 清空并将 `data` 置为 `None`
（`src/passes/infrastructure.py:112-117`）。
任何 Phase 2 pass 去读 `input_data` 都会拿到 `None` 并失败 —— 这是**故意的**，
由 `tests/unit/test_pass_diagnostics.py` 的
`test_only_ast_to_hir_reads_input_data` 守。原理见 [`invariants.md`](invariants.md) 第 1 条。

---

## 3. Phase 2 — 语义求解、规划、密封与降级发射（8 pass）

`src/passes/pipeline_def.py:48-57`。

| # | pass 类 (`name`) | 模块 | 职责 |
| - | ---------------- | ---- | ---- |
| 8 | `SemanticSolvePass` (`semantic-solve`) | `src/passes/semantic_solve.py` | 按依赖/SCC 求解 `PARAMETER`、guarded 类型、常量折叠、数组常量与引用绑定，产出 `solved_program` |
| 9 | `OperationPlanPass` (`operation-plan`) | `src/passes/operation_plan.py` | 基于已求解语义事实构造 `AccessPlan`、`CallPlan` 与 `IOPlan` 记录，产出 `planned_program` |
| 10 | `StorageLifecyclePlanPass` (`storage-lifecycle-plan`) | `src/passes/storage_lifecycle_plan.py` | 计算标量/派生类型 `TypeLayout`、`StoragePlan`、DATA 展开与 `LifecyclePlan` |
| 11 | `NameExportPlanPass` (`name-export-plan`) | `src/passes/name_export_plan.py` | 分配导出 ABI C++ 名字、构造 `ExportPlan` 并完成 `BoundNode` 准备 |
| 12 | `SemanticSealPass` (`semantic-seal`) | `src/passes/semantic_seal.py` | 将 `SemanticBuilder` 密封为不可变、按 ID 寻址的 `BoundProgram` |
| 13 | `BoundValidationPass` (`bound-validation`) | `src/passes/bound_validation.py` | 校验已密封 `BoundProgram` 的完备性与密封后旧模型隔离约束 |
| 14 | `BoundLoweringPass` (`bound-lowering`) | `src/passes/bound_lowering.py` | 编排 `src/lowering/bound_*.py` 将 `BoundProgram` 降级为 `CppTranslationUnit` 列表（`ctx._cpp_units`） |
| 15 | `EmitPass` (`emit`) | `src/passes/emit_pass.py` | 驱动 `CppEmitter` 将 `ctx._cpp_units` 发射为 `.cpp`/`.h` 源码文本（`ctx._emitted`） |

`SemanticSealPass`（#12）之后，`BoundProgram` 不可再写；`BoundValidationPass`（#13）确保没有未解析引用或悬空计划流入 lowering；`BoundLoweringPass`（#14）只通过 `EmissionContext` 与 `src/alforce/lowering/bound_*.py` 消费 `BoundProgram` 并产出经 `validate_translation_unit` 校验的 `CppIR`。
`EmitPass`（#15）的 `requires` 为 `{"_cpp_units", "mixed_build", "source_flag_ids_by_path", "external_module_file_ids", "f2cmod_file_headers"}`，`produces` 只有 `{"_emitted"}`。emitter 本身是无状态的（`src/alforce/cpp_ir/emitter.py`）。

---

## 4. 依赖校验：`PassPipeline` 在跑之前就检查

`PassPipeline.run()` 先调用 `_validate_deps()`（`src/passes/infrastructure.py:223`），做两件事：

1. **每 pass 的 `requires` 必须被某个 pass 的 `produces`（或初始 `{"parse_result"}`）覆盖**；
2. **拓扑序**：某个 `requires` 字段的第一个 producer 必须在该 pass **之前**。

运行期还有 `_dependency_gate`：非可选 pass 的依赖不满足 → 抛
`PassDependencyError`（**致命**，不是警告）。可选 pass 跳过并打 stderr 提示。
`--pass-filter` 调试模式下才降级为警告（LLVM `opt` 风格）。

契约细节见 [`pass-context.md`](pass-context.md)。

---

## 5. 单独跑一个 pass 的工具

```bash
# 跑到某 pass 停
--stop-after <pass-name>
# 只跑名字含子串的
--pass-filter <substr>
# LLVM opt 风格的 bisect
--bisect-limit N
# 每 pass 快照
--debug-pipeline [--dump-ir]
```

时间分布：

```bash
F2C_TIME_PASSES=1 python3 scripts_v2/run_pipeline.py <input>
```

或 `--time-passes`。单次转译任务内部是对共享 `PassContext` 的顺序遍历；在多文件/大语料场景下，`src/alforce/pipeline.py` 会按 `MODULE` 生产者/消费者关系做拓扑分层（Kahn 分层）+ 多进程均衡分批并行转译，并通过 `.f2cmod`（`src/alforce/hir/f2cmod.py`）跨层传递模块接口与类型元数据。
