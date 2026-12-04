# 架构章 — 索引

> 本目录讲**编译器内核**：一个 `.f` 文件怎么变成 `.cpp`/`.h`。
> 语料/协议/EDD/TDD 见仓库根的 [`../protocol.md`](../protocol.md)、
> [`../edd.md`](../edd.md)、[`../tdd.md`](../tdd.md)。

## 章节

本目录是**概念章**：讲清"为什么这样分层、边界在哪、靠什么强制"。

| 文件 | 内容 |
|---|---|
| [`pipeline.md`](pipeline.md) | 2 个 Phase、16 个 pass、它们各自的唯一职责 |
| [`ir-layers.md`](ir-layers.md) | 分层 IR（`SourceProgram` / `SemanticBuilder` / `BoundProgram` / `CppIR`）的职责边界与**禁止事项** |
| [`pass-context.md`](pass-context.md) | `PassContext` 契约、`requires`/`produces`、依赖门与 AST purge |
| [`walkthrough.md`](walkthrough.md) | **一个真实案例走完整条链**：`victim.f` 的 文本→tokens→AST→SourceProgram→BoundProgram→CppIR→C++，每步标出来源 pass |
| [`invariants.md`](invariants.md) | 8 条编译器不变量，以及每条由什么**强制**（不是靠约定） |
| [`branch-aware-hir.md`](branch-aware-hir.md) | Branch-aware HIR 架构规格（已合入主线）：源条件、批量语义求解、`BoundProgram`、ABI 与生产硬边界 |

### 逐行参考章 — [`../kernel/`](../kernel/)

概念章之后，若要**按代码逐字段/逐分支**理解某一层，读 [`../kernel/`](../kernel/)。
它是本手册的**详细设计文档**层：对每层/每个 pass 给出类名、字段、`requires`/`produces`、
算法步骤与行号，读者读完应能重放该层全部功能。

| 文件 | 内容（逐行级） |
|---|---|
| [`../kernel/lexer.md`](../kernel/lexer.md) | 词法层：fixed/free 两格式、Token/TokenKind、字面量、续行、关键字表 |
| [`../kernel/parser.md`](../kernel/parser.md) | 语法层：NodeType 全表、全部 AST dataclass、优先级表、分派表 |
| [`../kernel/hir.md`](../kernel/hir.md) | Branch-aware HIR：`SourceProgram`、`GuardArena`、`SemanticBuilder`、`BoundProgram` 与各类 Plan |
| [`../kernel/symbols-and-types.md`](../kernel/symbols-and-types.md) | 符号表、类型映射表、kind 默认、ABI 修饰、`intrinsics.py` 表 |
| [`../kernel/pass-infrastructure.md`](../kernel/pass-infrastructure.md) | `Pass`/`PassContext`/`PassResult`/`PassPipeline` 逐字段、依赖校验 |
| [`../kernel/passes-phase1.md`](../kernel/passes-phase1.md) | Phase 1 的 8 个 pass（源码解码与语义收集：`SourceProgram` → `collection_ready`） |
| [`../kernel/passes-phase2.md`](../kernel/passes-phase2.md) | Phase 2 前半的 4 个 pass（语义求解与规划：`SemanticSolve` → `NameExportPlan`） |
| [`../kernel/passes-phase3.md`](../kernel/passes-phase3.md) | Phase 2 密封与校验（`SemanticSeal` + `BoundValidation`） |
| [`../kernel/passes-phase4-6.md`](../kernel/passes-phase4-6.md) | Phase 2 降级与发射（`BoundLowering` + `Emit`） |
| [`../kernel/lowering.md`](../kernel/lowering.md) | lowering 逐域：HIR→CppIR 的映射表与算法 |
| [`../kernel/cpp-ir.md`](../kernel/cpp-ir.md) | CppIR 全部节点类、类型系统、emitter、transform |
| [`../kernel/abi.md`](../kernel/abi.md) | ABI 层：调用约定、名字修饰、参数包装 |
| [`../kernel/runtime.md`](../kernel/runtime.md) | C++ 运行时头文件的类型与 API 清单 |
| [`../kernel/pipeline-steps.md`](../kernel/pipeline-steps.md) | S1–S7 步骤脚本、调度器、步骤间产物 |

---

## 两个仓库，一个内核

```
/home/lurker/deepf2c/            主仓：编译器内核 + EDD/TDD 引擎
├── src/                         编译器内核（本目录的主角）
│   ├── lexer/   parser/         .f → dict AST
│   ├── hir/     passes/         dict AST → HIR → CppIR
│   ├── lowering/  cpp_ir/       HIR → CppIR → C++ 文本
│   ├── abi/                     调用约定 / 名字修饰 / 类型映射
│   ├── runtime/                 header-only C++ 运行时（生成码 #include 它）
│   └── steps/                   S1–S7 管线步骤脚本
├── scripts_v2/                  EDD 引擎 + 工具（test.py / edd_loop.py / …）
├── tests/                       TDD 的 case 集（e2e / unit / perf / codegen_check）
└── ALCorpora/                   ← 子模块（PDD 层）
    ├── alcorpora/               协议抽取 / 验证计划 / bench 机制
    ├── admit.py  bench.py       语料入库与验收 CLI
    ├── benchmark/<NNN>-<name>/  语料 + protocol.json + verification_plan.json
    └── skills/                  上语料的 skill
```

**子模块关系**：`.gitmodules:1-4` 声明 `ALCorpora` 指向
`https://github.com/LurkerPhD/ALCorpora.git`、branch `master`。主仓通过
`src/compile_commands.py:17`（`from alcorpora.tree_anchor import TREE, expand_tree`）
**直接 import 子模块的代码** —— 所以 `ALCorpora/` 不是可选附件，是内核的依赖。
`conftest.py:1-17` 与 `scripts_v2/__init__.py` 是"把子模块路径接上"的唯一入口。

---

## 内核一句话

```
.f/.f90 ──lex+parse──▶ parse.json (guarded parser / SourceProgram)
        ──[16 passes, 2 phases]──▶ .cpp/.h
```

- **Phase 1**（8 pass）：源码解码与语义收集（`SourceProgram` → `SemanticBuilder`），pass 8（index 7）后原始 `SourceProgram` 被销毁（`purge_ast_after_n_passes = 8`）。
- **Phase 2**（8 pass）：语义求解、规划、密封与降级发射（`SemanticSolvePass` → `OperationPlanPass` → `StorageLifecyclePlanPass` → `NameExportPlanPass` → `SemanticSealPass` → `BoundValidationPass` → `BoundLoweringPass` → `EmitPass`）。

细节见 [`pipeline.md`](pipeline.md)。

---

## 层与层的依赖方向（不许反向）

```
src/passes/     ──▶ src/lowering/ ──▶ src/cpp_ir/
   分析/AST/HIR         HIR→CppIR          C++ 语义 + emitter
```

`src/lowering/` 可以 import `cpp_ir` 和 `abi`，**反过来不行**；
`src/passes/` 可以 import `lowering`/`cpp_ir`，**反过来不行**。
这条约束在 `AGENTS.md` 的 "Rules for Any Modification #6" 与
`pyproject.toml [tool.importlinter]` 里都写着，并由
`tests/unit/test_layer_imports.py` 与 `tests/unit/test_arch_guards.py` 守。
见 [`ir-layers.md`](ir-layers.md)。
