# 架构 — Pass 管线

> **本文件是概念图**（Phase 划分与为什么）。要**逐行级**看每个 pass 的
> 算法/字段/顺序约束，读 [`../kernel/passes-phase1.md`](../kernel/passes-phase1.md)、
> [`../kernel/passes-phase2.md`](../kernel/passes-phase2.md)、
> [`../kernel/passes-phase3.md`](../kernel/passes-phase3.md)、
> [`../kernel/passes-phase4-6.md`](../kernel/passes-phase4-6.md)。

> 权威定义：`src/passes/pipeline_def.py`（自称 "SINGLE SOURCE OF TRUTH"）。
> 本文件逐 Phase 列出 42 个 pass 的唯一职责与依赖。
> 完整的 `requires`/`produces` 表见 [`../reference/passes.md`](../reference/passes.md)。

---

## 1. 总览

```
.f / .f90
   │  lexer + parser（S1–S3）
   ▼
parse.json  (dict AST, 带 __type__ 判别器)
   │
   │  ┌──────────────────────── 42 passes ────────────────────────┐
   │  │ Phase 1 (8)  dict AST → typed HIR                          │
   │  │ Phase 2 (15) 跨单元分析                                    │
   │  │ Phase 3 (9)  流 & ABI 分析 + pre-lowering HIR gate         │
   │  │ Phase 4 (6)  存储 & lowering:  HIR → CppIR                 │
   │  │ Phase 5 (3)  post-lowering 修补                            │
   │  │ Phase 6 (1)  CppIR → C++ 文本                              │
   │  └───────────────────────────────────────────────────────────┘
   ▼
.cpp / .h  (ctx._emitted)
```

入口：`create_full_pipeline()` (`src/passes/pipeline_def.py:64-89`) 返回一个
`PassPipeline`，并设置 `purge_ast_after_n_passes = 8`。

调度：`src/steps/step6_transpile.py`（transpile 这一步）。

### 各 Phase 的 pass 计数（与 docstring 的两处小出入）

`pipeline_def.py:67-73` 的函数 docstring 写 "Phase 2: 16 / Phase 3: 8"，
但**实际的列表长度**是：

| Phase | 列表                              | 数量         |
| ----- | --------------------------------- | ------------ |
| 1     | `_PHASE1_PASSES` (`:93-111`)  | **8**  |
| 2     | `_PHASE2_PASSES` (`:114-130`) | **15** |
| 3     | `_PHASE3_PASSES` (`:133-161`) | **9**  |
| 4     | `_PHASE4_PASSES` (`:164-171`) | **6**  |
| 5     | `_PHASE5_PASSES` (`:174-178`) | **3**  |
| 6     | `_PHASE6_PASSES` (`:181-183`) | **1**  |
|       | **合计**                    | **42** |

总数 **42** 是对的（`pipeline_def.py:65` 自己也写 42）。
Phase 2/3 的整除有出入：列表是权威，docstring 的 16/8 是笔误。
（Phase 3 的注释里 pass 序号从 24 开始 —— 因为 Phase 2 末尾的注释编号跳到 24，
见 `pipeline_def.py:130-133`；序号注释与实际索引偶有错位，**以列表顺序为准**。）

---

## 2. Phase 1 — dict AST → typed HIR（8 pass）

`src/passes/pipeline_def.py:93-111`。**这是唯一允许读 `input_data`（原始 AST）的 Phase**。

| # | pass                                                       | 职责                                                |
| - | ---------------------------------------------------------- | --------------------------------------------------- |
| 0 | `FortranASTToHIRPass` (`ast_to_hir.py`)                | dict AST → typed HIR 节点；设`is_array` 等       |
| 1 | `HIRValidationPass` (`hir_validation.py`)              | HIR 结构校验（H001–H006），失败即停                |
| 2 | `SymbolCollectorPass` (`symbol_collector.py`)          | 全局符号表、COMMON block                            |
| 3 | `ModuleUsePass` (`module_use_pass.py`)                 | module 变量 + USE 导入映射；设`mixed_build`       |
| 4 | `CrayPointerResolverPass` (`cray_pointer_resolver.py`) | Cray pointee →`HirSymbol` 字段                   |
| 5 | `StatementFunctionPass` (`stmt_func_detect.py`)        | **检测语句函数，必须在 implicit typing 之前** |
| 6 | `ImplicitResolverPass` (`implicit_resolver.py`)        | 隐式类型解析                                        |
| 7 | `EntryExpanderPass` (`entry_expander.py`)              | ENTRY 点检测                                        |

**pass 5 与 6 的顺序是硬约束**（`pipeline_def.py:99-108` 的长注释）：
`ImplicitResolverPass` 要问"这个名字是不是本单元定义的语句函数？"，
而这个答案在 `HirAssignment.is_stmt_func` 上，**由 `StatementFunctionPass` 写入**。
顺序反了 → 一个"定义了但从不调用"的语句函数会被当成变量，
生成 `f2c_i4 and_ = {0};` 与 emitter 的 `auto and_ = [&](...)` lambda
**重复定义**（'redefinition of and_'）。

**Phase 1 结束即销毁 AST**：`create_full_pipeline()` 设
`purge_ast_after_n_passes = 8`，第 8 个 pass 之后 `PassPipeline._maybe_purge_ast`
把 `data` 换成 `None`（`src/passes/infrastructure.py:621-627`）。
任何 Phase 2+ 的 pass 去读 `input_data` 都会拿到 `None` 并崩 —— 这是**故意的**，
由 `tests/unit/test_pass_diagnostics.py` 的
`test_only_ast_to_hir_reads_input_data` 守。原理见 [`invariants.md`](invariants.md) 第 1 条。

---

## 3. Phase 2 — 跨单元分析（15 pass）

`src/passes/pipeline_def.py:114-130`。

| pass                        | 职责                                                          |
| --------------------------- | ------------------------------------------------------------- |
| `KindResolutionPass`      | 解析 USE 导入的 kind selector 名                              |
| `CharLenResolutionPass`   | 解析 USE 导入的 CHARACTER 长度                                |
| `CommonLayoutPass`        | COMMON 字节偏移与成员类型                                     |
| `EquivAnalyzerPass`       | EQUIVALENCE 组收集                                            |
| `CommonLoweringPass`      | COMMON → CppIR 节点（在 equiv 之后）                         |
| `BlockDataPass`           | BLOCK DATA 的 DATA 初始化                                     |
| `TypeDeclPass`            | 类型声明收集；struct 布局（`mixed_build` 时镜像编译器 ABI） |
| `DeclResolutionPass`      | 所有声明 →`HirSymbol.cpp_type`                             |
| `ParamTypeResolutionPass` | PARAMETER 类型解析（void\* 解引用）                           |
| `FormatCollectorPass`     | FORMAT label → format string 映射                            |
| `NamelistResolvePass`     | NAMELIST 组 → 变量列表                                       |
| `CrossFileMapPass`        | 函数 → 定义它的文件映射（`func_def_file`）                 |
| `CharLenPass`             | `CHARACTER*(*)` 检测 → `HirSymbol`                       |
| `ArrayResultPass`         | 数组值函数的结果检测                                          |
| `CalleeSignaturePass`     | 预计算 callee 参数类型（`callee_signatures`）               |

---

## 4. Phase 3 — 流 & ABI 分析 + pre-lowering gate（9 pass）

`src/passes/pipeline_def.py:133-161`。这一 Phase 里有三处**顺序是硬约束**，
每处都有事故记录（注释写在 `pipeline_def.py:139-159`）：

| pass                             | 职责                                       | 顺序约束                                                                                                                                                                                         |
| -------------------------------- | ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `OperatorOverloadResolvePass`  | 解析 OPERATOR/ASSIGNMENT 重载              |                                                                                                                                                                                                  |
| `FlowAnalysisPass`             | DO 循环流分析                              |                                                                                                                                                                                                  |
| `GenericInterfaceResolvePass`  | 解析 generic interface 调用                |                                                                                                                                                                                                  |
| `CrossFileIncludePass`         | 跨文件`#include` 指令                    |                                                                                                                                                                                                  |
| `ExprTypeResolutionPass`       | 解析每个 HIR 表达式的语义类型              |                                                                                                                                                                                                  |
| `CallABIClassifierPass`        | 分类调用实参 ABI →`HirCallArg`          | **必须在 ExprTypeResolution 之后**：隐藏的 CHARACTER 长度来自实参的语义类型（`HirExpr.cpp_type`），只有类型 pass 跑完才存在                                                              |
| `CallArgCountPass`             | 每个 callee 的最大 ABI 槽位数              | **必须在 CallABIClassifier 之后**：槽位数包含 classifier 写在 `HirCallArg` 上的隐藏 CHARACTER 槽；跑早了会把一个多出 CHARACTER 实参的 callee 少垫一个槽，C++ 构建报 'too many arguments' |
| `ForwardDeclPass`              | 跨文件前向声明                             | **必须在 CallABIClassifier 之后**：`_count_call_args → max_call_arg_counts` 读 `arg_abi`/`char_len` 分类；跑早了会让 fallback extern 预留的 `void*` 槽太少                        |
| `HIRPreLoweringValidationPass` | lowering 前的 HIR gate（C4 + H007 + H008） | 必须在本 Phase 最后：它要求符号表、external-module map、表达式语义类型都已填充                                                                                                                   |

`HIRPreLoweringValidationPass`（`src/passes/hir_validation.py:37-67`）继承
`HIRValidationPass`，在结构校验之外**额外**强制：

- **H007**：每个变量引用都能在符号表里解析；
- **H008**：每个 HIR 表达式都带非 `None` 的 `cpp_type`。

这两道 gate 存在的意义是：让 lowering **可以放心直接读符号/表达式字段**，
而不用写"取不到就给默认值"的兜底（`HIRPreLoweringValidationPass` 的 docstring，audit 3.5）。
语义权威在 `src/hir/params.py`（单元 PARAMETER 的判定由 `collect_unit_param_decls`
这一**唯一**遍历提供，两个消费者都 import 它，不许各写一份）。

---

## 5. Phase 4 — 存储 & lowering（6 pass）

`src/passes/pipeline_def.py:164-171`。

| pass                     | 职责                                                               |
| ------------------------ | ------------------------------------------------------------------ |
| `SaveParamPass`        | SAVE/PARAMETER 的符号表登记                                        |
| `ParamCollectPass`     | PARAMETER 常量收集（`param_globals` / `param_values_by_unit`） |
| `BlockDataGenPass`     | BLOCK DATA 构造函数生成                                            |
| `CharToHollerithPass`  | CHARACTER→INTEGER 的 Hollerith 转换                               |
| `HollerithResolvePass` | HOLLERITH→CHARACTER（目标为 CHARACTER 时）                        |
| `LowerToCppIRPass`     | **Fortran → CppIR lowering**（本 Phase 的主角）             |

`LowerToCppIRPass` 的 `requires` 是全库最长的（30+ 个 ctx 字段，见
[`../reference/passes.md`](../reference/passes.md)），因为 lowering 是
"把所有分析结果一次性消费掉"的地方。它的输出是 `ctx._cpp_units`（`List[CppTranslationUnit]`）。

---

## 6. Phase 5 — post-lowering 修补（3 pass）

`src/passes/pipeline_def.py:174-178`。这些在 CppIR 已经生成之后运行：

| pass                     | 职责                        |
| ------------------------ | --------------------------- |
| `CrayPointerFixupPass` | Cray pointer 修补           |
| `CommonDataInitPass`   | COMMON 数据初始化           |
| `WriteFuncHoistPass`   | 从单项 WRITE 中提升函数调用 |

---

## 7. Phase 6 — 发射（1 pass）

| pass                            | 职责                                                |
| ------------------------------- | --------------------------------------------------- |
| `EmitPass` (`emit_pass.py`) | CppIR →`.cpp`/`.h` 文本，写入 `ctx._emitted` |

`EmitPass` 的 `requires` 只有两个：`{"_cpp_units", "mixed_build"}`，
`produces` 只有 `{"_emitted"}`（`src/passes/emit_pass.py:32-33`）。
emitter 本身是**无状态的**（每个 `emit_*` 是纯函数，`src/cpp_ir/emitter.py:1-6`）。

---

## 8. 依赖校验：`PassPipeline` 在跑之前就检查

`PassPipeline.run()` 先 `_validate_deps()`（`src/passes/infrastructure.py:520-526`），
再做两件事：

1. **每 pass 的 `requires` 必须被某个 pass 的 `produces` 覆盖**（`:633-649`）；
2. **拓扑序**：某个 `requires` 字段的第一个 producer 必须在该 pass **之前**（`:651-665`）。

运行期还有 `_dependency_gate`（`:594-619`）：非可选 pass 的依赖不满足 → 抛
`PassDependencyError`（**致命**，不是警告）。可选 pass 跳过并打 stderr 提示。
`--pass-filter` 调试模式下才降级为警告（LLVM `opt` 风格）。

契约细节见 [`pass-context.md`](pass-context.md)。

---

## 9. 单独跑一个 pass 的工具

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
F2C_TIME_PASSES=1 pypy3 scripts_v2/run_pipeline.py <input>
```

或 `--time-passes`。`src/passes/infrastructure.py:479-495` 说明为什么存在：
LAPACK（2339 文件）在 transpile 里跑几分钟**没有任何输出**，
"时间花在哪个 pass" 一度无法回答。测量表明整条管线是**对共享 `PassContext` 的一次
顺序遍历**，这也是它**不能像 step3_parse 那样按文件并行**的原因。
