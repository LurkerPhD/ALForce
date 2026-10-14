# ALForce 开发技术手册 (`docs/`)

> **这是给"改这个编译器的人"看的手册，不是用户手册。**
> 面向的读者是：要给 `src/` 加一个 pass、要给 `ALCorpora/` 加一个语料、
> 要读懂"为什么这条 EDD 流程这样设计"的开发者与 AI agent。

---

## 手册结构

**结构参照 [LLVM](https://llvm.org/docs/)**，取它的分层方式：

| LLVM 的层                                          | 本手册对应                                                                                              |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| Getting Started                                    | [`01-getting-started.md`](01-getting-started.md)                                                       |
| Architecture（Target-Independent / Pass 基础设施） | [`architecture/`](architecture/)                                                                       |
| Writing a Pass                                     | [`architecture/pass-context.md`](architecture/pass-context.md) + [`contributing.md`](contributing.md) |
| Testing / Development Process                      | [`testing.md`](testing.md)、[`contributing.md`](contributing.md)                                      |
| Reference（指令表、类型表）                        | [`reference/`](reference/)                                                                             |

---

## 项目是什么：两个仓库 + 三层

ALForce 是一个 **Fortran → C++ 转译器**，生成的 C++ 与原 Fortran 在
**调用约定 / ABI 层二进制兼容**（`README.md:7`）。它不是一个独立产品，而是
一个**开发引擎**，靠真实项目驱动自己的演进。

**要解决的难题**：面向工业级 CAE 求解器——直接重写数百万行 Fortran 不现实，
而常规翻译工具产出的 C++ 无法与未翻译的 Fortran 互相调用。ALForce 在调用约定层
做到**双向**二进制兼容：翻译后的 C++ 可被尚未翻译的 Fortran 直接调用，未翻译的
Fortran 也可被已翻译的 C++ 调用；两个方向都无需重编译、无需胶水层。因此迁移可以
**按文件、按目录增量推进**，任意处混合编译，随时可停可回退。

**核心既是转译器，也是一套 harness 工程**：每个环节都由自上而下设计的通用 Python
脚本 + 尽可能少的 agent 编排驱动；每次 agent 调用都有严格的脚本门禁检查——在利用
agent 泛化能力的同时消除不确定性。人只负责提出需求与语料。

```
                  ┌─────────────────────────────────────────────┐
   层 1  PDD      │  ALCorpora/  (git submodule)                │
   拉语料          │  把真实 Fortran 项目规范化成:                  │
   (Project-      │    · 构建协议  protocol.json (compile-db 超集) │
    Driven)       │    · 验证协议  verification_plan.json          │
                  └───────────────────┬─────────────────────────┘
                                      │ 协议是数据,机器无关;部署事实(config)随机器
                                      ▼
                  ┌─────────────────────────────────────────────┐
   层 2  EDD      │  scripts_v2/  (本仓库)                      │
   在真实项目上跑   │  在真实项目上逐 stem 做 Fortran→C++ 替换,      │
   (Error-Driven) │  每个替换都 build + benchmark 验证             │
                  │  失败 → 隔离成最小复现 tests/gap_*             │
                  └───────────────────┬─────────────────────────┘
                                      │ 最小复现 = 一个会 FAIL 的测试用例
                                      ▼
                  ┌─────────────────────────────────────────────┐
   层 3  TDD      │  tests/  →  src/  (本仓库) 转译器自己的开发     │
   按 case 驱动    │  只被最小复现案例集驱动，只对最小复现案例集负责     │
   (Test-Driven)  │  全量回归 0 FAIL / 0 DIFF 是唯一的 gate       │
                  └─────────────────────────────────────────────┘
```

数据流一句话：**真实项目 →(PDD 规范化)→ 构建/验证协议 →(EDD 在上面跑转换)→
f2c 的 error →(隔离)→ 最小复现 →(TDD 修 `src/`)→ 更强的转译器 → 回到 EDD。**

选语料、写协议、跑 gate 的完整说明见 [`00-overview.md`](00-overview.md)；
三层如何首尾咬合的**全景流程图**见 [`flows.md`](flows.md)；
两个仓库的关系见 [`architecture/README.md`](architecture/README.md)。

---

## 成果基线（四个真实工程）

四个基准都是公开的工业级 Fortran 项目，比对的是 **Fortran 原版与 C++ 版在同一算例集上的
输出一致性**。四项均已完成**整体全 C++ 替换**，并各自通过正确性基准：

| 基准工程 | 规模 | C++ 替换 | 正确性指标 | 性能指标 |
|---|---|---|---|---|
| NASTRAN-95 | 1,850 文件 / 41.7 万行 F77 | 全部由 C++ 替换 | 132 项 PASS、0 FAIL | 与 Fortran 相当（部分场景更快）；A/B 对锚 **1.010**，耗时 3.059s |
| MYSTRAN | 1,964 文件 / 27.3 万行 F90 | 全部由 C++ 替换 | 485 项 PASS、0 FAIL | 已达 **1.1×** 门限；A/B 对锚 **1.007**，耗时 48.614s |
| Reference-BLAS | 169 文件 / 4.8 万行 | 全部由 C++ 替换 | 自校验 0 误差：31.6 万项全通过 | 与 Fortran 相当，≈ **1.05** |
| Reference-LAPACK | 2,141 文件 / 91.0 万行 | 全部由 C++ 替换 | 计划断言 215 项 PASS、0 FAIL；自校验 544.4 万项零误差 | 与 Fortran 相当；A/B 对锚 **1.009**，耗时 117.541s |

说明：

- **规模**为库源码文件的行数（含注释与空行），不含各工程的测试代码与第三方子模块。
  去掉注释与空行后，NASTRAN-95 约 25.3 万行、MYSTRAN 约 13.4 万行。
- **A/B 对锚**：同机交替跑当前构建与锚定二进制（锚 = `all_pass` 归档的二进制，
  sha 与 `META` 核对一致），三次比值即上表 1.010 / 1.007 / 1.009；MYSTRAN 的锚区间
  与 current 区间不重叠，即真差异约 0.8%，在 1.02 门限之内。方法见 [`performance.md`](performance.md)。
- LAPACK 的 215 项计划断言 `require_zero`（numeric error / other error / failed）全过。
- 数据截至 **2026-09** 的基准快照（2026-09-27 归零重跑）；实时数字以
  [`benchmarks/history/`](reference/data-structures.md) 的归档为准。

---

## 两种用法与理论极限

**面向用户：继续开发转译器的流程**——在用户有继续开发意愿、且能调用 agent 与大语言模型
的前提下，用户只需提供语料项目即可；harness 会**自验证地**自动生成所需的构建协议、
验证协议、状态表与混合构建脚本。agent 承担需要泛化判断的环节，人只需提出目标。

**也可退化成纯增量转译流程**——同一套 harness 也能只当工具用：不依赖 agent，对目标
Fortran 项目做增量转译。手动建好构建协议与验证协议（只需一次），之后便可按制定的策略
（二分法 / 逐项）增量替换、增量验证，直至找出目标项目转为 C++ 的**最大成功集合**。

**主开发方法：基于语料的 TDD**——转译器自身该支持什么、哪里还有缺陷，全部由语料项目倒推：
在真实 Fortran 工程上跑转译与验证，失败用例缩成最小复现回灌给转译器修复，再全量回归，
直到全绿。开发进度由语料推进，不由主观排期。

**流程本身也有测试**——`scripts_v2/tests/` 下有一套 dummy 工程测试，尽最大可能排除
"流程 bug 带来的假阳性 / 假阴性"（见 [`testing.md`](testing.md)）。

**理论极限**——GitHub 上自带验证的开源 Fortran 项目极多，每一个都是现成的语料来源。
语料不竭，转译器就能持续逼近完备：理论上可以无限趋近于完美的 Fortran→C++ 转译器。

---

## 阅读地图

**第一次来，按这个顺序读：**

1. [`00-overview.md`](00-overview.md) —— 两仓库 / 三层 / 一张数据流图
2. [`01-getting-started.md`](01-getting-started.md) —— 环境、跑一次转换、跑一次回归
3. [`architecture/`](architecture/) —— 编译器内核（Pass 管线 / 三层 IR / PassContext / 不变量）

**要把某一层照代码重放出来**（"详细设计文档"层）：读相应的逐行参考章——
[`kernel/`](kernel/README.md)（编译器各层）、[`engine/`](engine/README.md)（EDD/TDD 引擎）、
[`pdd/`](pdd/README.md)（语料层）、[`reference/data-structures.md`](reference/data-structures.md)（全部 schema）。

**按任务读：**

| 我要做的事                  | 读                                                                                                                                                                                                             |
| --------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 加一个 pass / 改 lowering   | [`architecture/pipeline.md`](architecture/pipeline.md)、[`contributing.md`](contributing.md)、[`kernel/pass-infrastructure.md`](kernel/pass-infrastructure.md)、[`kernel/lowering.md`](kernel/lowering.md) |
| 看一个源文件怎么一步步变成 C++ | [`architecture/walkthrough.md`](architecture/walkthrough.md)（真实案例，逐站地面真值 + 来源 pass）                                                                                                        |
| 搞清楚某层的确切代码事实    | [`kernel/`](kernel/README.md) 对应章（lexer/parser/hir/…）                                                                                                                                                   |
| 搞清楚哪一层该放什么代码    | [`architecture/ir-layers.md`](architecture/ir-layers.md)                                                                                                                                                      |
| 让 pass 读 ctx 不报依赖错   | [`architecture/pass-context.md`](architecture/pass-context.md)                                                                                                                                                |
| 加一个语料                  | [`protocol.md`](protocol.md)、[`pdd/`](pdd/README.md)、[`contributing.md`](contributing.md)                                                                                                                 |
| 跑/理解 all-C++ gate        | [`edd.md`](edd.md)、[`engine/edd-loop.md`](engine/edd-loop.md)、[`reference/scripts.md`](reference/scripts.md)                                                                                              |
| 看三层如何首尾咬合的全景图  | [`flows.md`](flows.md)（语料转译验证闭环 + `test.py run` 双线真值链，含 drawio 源）                                                                                                                          |
| 从一个真实 error 造最小复现 | [`tdd.md`](tdd.md)、[`skills.md`](skills.md)                                                                                                                                                                 |
| 跑测试 / 加测试             | [`testing.md`](testing.md)                                                                                                                                                                                    |
| 查某个 JSON/YAML 的字段     | [`reference/data-structures.md`](reference/data-structures.md)                                                                                                                                                |
| 量性能 / 判回归             | [`performance.md`](performance.md)                                                                                                                                                                            |
| 报错查不到原因              | [`troubleshooting.md`](troubleshooting.md)                                                                                                                                                                    |

---

## 文件清单

| 文件                                                            | 一句话                                                                                                                        |
| --------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| [`README.md`](README.md)                                       | 本文件：参照说明 + 阅读地图                                                                                                   |
| [`00-overview.md`](00-overview.md)                             | 两仓库 / 三层（PDD/EDD/TDD）/ 数据流总览                                                                                      |
| [`flows.md`](flows.md)                                         | **全景流程图**：语料转译验证闭环（PDD→EDD→TDD）；drawio 可编辑源 + 纯 Python 生成的 SVG（Markdown 直接渲染） |
| [`01-getting-started.md`](01-getting-started.md)               | 环境、最小转换、最小回归、常用命令                                                                                            |
| [`architecture/README.md`](architecture/README.md)             | 架构章索引 +`src/` 目录地图                                                                                                 |
| [`architecture/pipeline.md`](architecture/pipeline.md)         | 6 Phase / 42 pass 的完整管线                                                                                                  |
| [`architecture/ir-layers.md`](architecture/ir-layers.md)       | dict AST / HIR / CppIR 三层职责与禁止事项                                                                                     |
| [`architecture/pass-context.md`](architecture/pass-context.md) | `PassContext` 契约、`requires`/`produces`、依赖门                                                                       |
| [`architecture/walkthrough.md`](architecture/walkthrough.md)   | **完整实例**：`victim.f` 文本→tokens→AST→HIR→ctx→CppIR→C++，逐站标出来源 pass                                          |
| [`architecture/invariants.md`](architecture/invariants.md)     | 8 条编译器不变量与它们的强制手段                                                                                              |
| [`protocol.md`](protocol.md)                                   | PDD 层：构建协议 / 验证协议 /`${TREE}` / `@{objects}`                                                                     |
| [`edd.md`](edd.md)                                             | EDD 层：flip、状态表、allcpp 基线、gate 判据                                                                                  |
| [`tdd.md`](tdd.md)                                             | TDD 层：gap 测试、最小复现、`src/` 修改纪律                                                                                 |
| [`testing.md`](testing.md)                                     | CMake 测试系统、`test.py`、perf 套件、unit 测试                                                                             |
| [`skills.md`](skills.md)                                       | **全部 skill 的契约**：`.github/skills/` 16 个 + `ALCorpora/skills/` 2 个，逐 skill 的输入/输出/CLI/禁止项/调用关系 |
| [`performance.md`](performance.md)                             | `all_pass` 滚动基线、A/B 方法、`-falign-functions=64`                                                                     |
| [`contributing.md`](contributing.md)                           | 从哪开始、加 pass、加语料、提交纪律                                                                                           |
| [`troubleshooting.md`](troubleshooting.md)                     | 常见失败模式与真实案例                                                                                                        |
| [`reference/passes.md`](reference/passes.md)                   | 42 个 pass 的名字与`requires`/`produces` 表                                                                               |
| [`reference/scripts.md`](reference/scripts.md)                 | 每个脚本的 flag / 用法                                                                                                        |
| [`reference/runtime-and-abi.md`](reference/runtime-and-abi.md) | 运行时头文件与 Fortran→C++ ABI 类型表                                                                                        |
| [`reference/glossary.md`](reference/glossary.md)               | 术语表（stem / flip / allcpp / protocol …）                                                                                  |
| [`reference/data-structures.md`](reference/data-structures.md) | **全部持久化结构的逐字段 schema**（config / protocol / plan / state / todo / META / driver_map …）                     |

### Per-feature 语法参考 & 项目实务章

| 目录 | 内容 |
|---|---|
| [`syntax/`](syntax/index.md) | **Per-feature 语法→C++ 映射**（55 文件 / ~590 条明细）：types / declarations / control-flow / arrays / strings / io / procedures / f90-features，每条含 lexer→parser→AST→codegen→runtime |
| [`project/`](project/workflows.md) | 项目实务：`workflows.md`（TDD/EDD/find_bad_apples 伪代码+流程图）、`edd-loop-workflow.md`、`layer3-protocol-design.md`、`mystran-build.md`、`nastran-build.md`、`siege-workflow.md` |
| [`reference/pitfalls.md`](reference/pitfalls.md)、[`reference/quick-ref.md`](reference/quick-ref.md) | 常见坑、速查 |
| [`reference/codegen.md`](reference/codegen.md)、[`reference/compatibility.md`](reference/compatibility.md) | 代码生成约定、编译器/ABI 兼容性 |
| [`reference/mystran-perf-baseline.md`](reference/mystran-perf-baseline.md)、[`reference/lapack-perf-baseline.md`](reference/lapack-perf-baseline.md) | 两份性能基线 |

### 逐行参考章（详细设计文档）

上表是**概念章**；若要按代码**逐字段/逐分支**重放某一层，读下面这几个目录。
它们是本手册的"详细设计文档"层——给一个完全不了解本项目的 agent 也能照着重放。

| 目录                           | 内容                                                                                                                                                      |
| ------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [`kernel/`](kernel/README.md) | **编译器内核**逐行级：lexer / parser / HIR / 符号与类型 / pass 基础设施 / 6 个 Phase 的每个 pass / lowering / CppIR / ABI / runtime / pipeline 步骤 |
| [`engine/`](engine/README.md) | **EDD/TDD 引擎**逐行级：`edd_mods.edd_flow()` 主循环、编排与构建侧（flip/verify/build/generic_builder）、全部工具脚本                             |
| [`pdd/`](pdd/README.md)       | **PDD 语料层**逐行级：`alcorpora/` 核心包（tree_anchor / verification_plan / seams …）、语料入库与验收                                           |

---

## 本手册与代码的关系

本手册**取代**了旧的开发文档集（位于 `docs/`，此前以 `docs/` 维护）：它是开发文档，
不是修改记录。旧集中仍是开发文档的内容已并入本手册并在下方给出新位置；旧集中属于
**修改记录/历史计划**的部分（audit series、code review、v1-era 计划等）不并入。

| 旧 `docs/` 内容 | 现位置 |
|---|---|
| `syntax/`（Per-feature 语法→C++ 映射，55 文件 / ~590 条） | [`syntax/`](syntax/index.md) |
| `codegen.md`、`compatibility.md` | [`reference/codegen.md`](reference/codegen.md)、[`reference/compatibility.md`](reference/compatibility.md) |
| `project/`（workflows / edd-loop / layer3 / mystran-build / nastran-build / siege） | [`project/`](project/workflows.md) |
| `reference/`（pitfalls / perf baselines / quick-ref） | [`reference/`](reference/pitfalls.md) |
| `spec/`（总览 / IR 符号表 / 架构 / ABI / 语法矩阵 / CLI） | [`00-overview.md`](00-overview.md)、[`kernel/`](kernel/README.md)、[`architecture/`](architecture/README.md)、[`syntax/index.md`](syntax/index.md)、[`01-getting-started.md`](01-getting-started.md) |
| `architecture.md` | [`architecture/`](architecture/README.md)、[`kernel/`](kernel/README.md) |
| `competitor-research.md` | [`reference/competitor-research.md`](reference/competitor-research.md) |
| `templates/CMakeLists.txt.target` | [`templates/CMakeLists.txt.target`](templates/CMakeLists.txt.target) |

本手册是**自足**的：从任一页出发都能在其中找到全部所需内容。手册与代码若冲突，
**以代码为准**。所有事实取自代码，关键论断带 `文件:行号`；无法从代码确认处标注"待确认"。
