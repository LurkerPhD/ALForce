# 00 — 总览

> 本文件回答三个问题：**ALForce 是什么？两个仓库怎么分工？三层（PDD/EDD/TDD）怎么驱动？**
> 细节散在各个专章，这里只给骨架和链接。

---

## 1. 一句话

ALForce 是一个 **Fortran → C++ 转译器**，生成的 C++ 与原 Fortran
**ABI 二进制兼容**（Fortran 调用方可以不改代码直接调用生成的 C++ 函数，反之亦然，
`README.md:7`）。它的开发方式不是"写功能"，而是**用真实项目当语料、用 error 当需求、
用测试当唯一验收**。

---

## 2. 两个仓库

| 仓库                                         | 角色                       | 关键内容                                                                                            |
| -------------------------------------------- | -------------------------- | --------------------------------------------------------------------------------------------------- |
| `<repo>`（主仓）             | 编译器内核 + EDD/TDD 引擎  | `src/`（16-pass branch-aware 管线）、`scripts_v2/`（EDD 引擎）、`tests/`（case 集）        |
| `<repo>/ALCorpora`（子模块） | **PDD 层**，语言无关 | `alcorpora/`（协议抽取消）、`benchmark/<NNN>-<name>/`（语料 + 协议）、`admit.py`/`bench.py` |

子模块声明在 `.gitmodules:1-4`。主仓**直接 import** 子模块代码 ——
`src/compile_commands.py:17` 写着 `from alcorpora.tree_anchor import TREE, expand_tree`。
两者由 `conftest.py`（pytest）和 `scripts_v2/__init__.py`（生产入口）把路径接上，
是"唯一入口"，别在别处再插 `sys.path`。

---

## 3. 三层：PDD / EDD / TDD

`AGENTS.md` 把三层定义成一张表，这里展开讲：

### 层 1 — PDD（Project-Driven Development），在 `ALCorpora`

**官方叙述**：持续引入**真实、成熟**的 Fortran 项目，作为**语料的来源**和
**开发需求的来源**。

**做什么**：把一个合法项目规范化成恰好两份产物（`ALCorpora/README.md:24-27`）：

- **构建协议** `protocol.json` —— "这个项目怎么被构建？" 它是
  **compile database 的超集**（`compile_commands` + `products`/`generated_inputs`/
  `prepare`/`build`/`tests`/`support_files`…）。
- **验证协议** `verification_plan.json` —— "怎么知道这次运行是对的？"

语料本身放在 `ALCorpora/benchmark/<NNN>-<name>/`，里面有检出 + 两份协议。
详见 [`protocol.md`](protocol.md)。

### 层 2 — EDD（Error-Driven Development），在 `scripts_v2/`

**官方叙述**：在一个真实 Fortran 项目上做转换，先将所有 fortran 源代码转为 cpp 源代码，
然后递增式的将原 .f/.f90 文件翻转为对应的 .cpp 加入编译。由于是递增式的翻转，一旦出现
构建、运行错误，一定与刚翻转的 stem 集合有关。利用 agent 的泛化能力找出 **f2c 引入的
编译/运行错误**，把它们抽成**最小复现案例**。

**做什么**：在一个真实项目上**逐 stem/二分法取集合**（一个 stem = 一个翻译单元）把 Fortran 换成
C++，每个替换都跑 **build + benchmark** 验证；失败的 stem 被隔离成 `tests/gap_*`
的最小复现。EDD **绝不直接修改转译器 `src/`**。详见 [`edd.md`](edd.md)。

### 层 3 — TDD（Test-Driven Development），在 `tests/` → `src/`

**官方叙述**：完全依靠最小复现案例集 **驱动转译器自身的开发** —— 不靠人工排期，也只对最小
复现案例集负责。

**做什么**：`todo_v2.yml` 是最小复现案例集的状态表，取第一个失败的 case，改 `src/`，
跑全量回归，全绿才提交。TDD 是**唯一被授权改 `src/` 的层**。详见 [`tdd.md`](tdd.md)。

---

## 4. 两仓三层系统全景架构图（L0）

```mermaid
flowchart TB
    subgraph REPO_CORP["子模块仓: ALCorpora/ (层 1 · PDD 语料协议层)"]
        CORPUS["真实 Fortran 工程\nNASTRAN-95 / MYSTRAN / LAPACK / ..."]
        ADMIT["admit.py / bench.py\nonboard/extract.py + seams.py + volatiles.py"]
        PROTO["protocol.json + verification_plan.json\nTREE 占位符锚定 (alcorpora/tree_anchor.py)"]
        CORPUS --> ADMIT --> PROTO
    end

    subgraph REPO_MAIN["主仓库: ALForce (编译器内核 + Temporal/SQLite EDD 引擎 + TDD 门禁)"]
        subgraph KERNEL["转译器内核: src/alforce/"]
            PIPE["7 步外层调度 (pipeline.py)\nDiscover / Survey / Preproc / Parse / Fallback / Transpile / Package"]
            PASSES["16-Pass M2 Bound 管线 (pipeline_def.py)\nPass 0-7 收集 -> AST Purge -> Pass 8-13 求解封印 -> Pass 14-15 降维发射"]
            RT["C++17 Header-Only Runtime (runtime/)\nUnitInfo 状态机 + fortran_io_bridge.h + char_scalar_traits + array_traits"]
            PIPE --> PASSES --> RT
        end

        subgraph ORCH["层 2 · EDD 编排控制面: scripts_v2/orch/ + scripts_v2/edd/"]
            TEMPORAL["Temporal 工作流层级\nEddWorkflow -> BisectWorkflow -> FixWorkflow -> TddWorkflow"]
            DB[(".alforce/state.db\nSQLite WAL 唯一状态权威")]
            OBS["只读观测与监督面\nprojection.py -> Textual watch.py\nMonitor 定时巡检 + Supervisor MCP (15 Tools)"]
            BUILD["增量混编构建与基准裁决\ngeneric_builder.py + flip.py + alcorpora/verify/suite.py"]
            TEMPORAL --> BUILD
            TEMPORAL --> DB
            OBS <--> DB
        end

        subgraph TDD["层 3 · TDD 最小复现与机械门禁: tests/ -> src/alforce/"]
            GAP["tests/gap_*.f + todo_v2.yml\n(先提交可稳定复现的 FAIL 用例)"]
            GATE["全量验证与静态门禁\ntest.py (4 配置: gfortran/ifort x i4/i8)\npytest / ruff / mypy / import-linter\ncheck_runtime_abi_hygiene.py / check_harness_invariants.py"]
            GAP --> GATE
        end
    end

    PROTO -->|"部署事实 f2c_corpus.json\n+ compile_commands.py"| TEMPORAL
    BUILD -->|"调用转译器产出 cpp_candidates"| PIPE
    BUILD -.->|"BUILD_FAIL / CRASHED / DIFF / TIMEOUT\nFixWorkflow 隔离最小复现"| GAP
    GATE -->|"TddWorkflow 唯一授权修改 src/alforce/\n全绿后 reconvert 回到 EDD"| KERNEL
```

**这张图里三个"绝不"**（违反会破坏整个机制）：

1. EDD 绝不改 `src/`；
2. 最小复现必须是**已提交的、当前会 FAIL 的** case（§10 硬性要求）；
3. TDD 绝不改 `tests/`（不许弱化已有测试）。

---

## 5. 验收门禁（一句话版）

MYSTRAN/NASTRAN95/Reference-LAPACK 是已经用于驱动转译器开发的语料项目，其包含的所有Fortran
都成功的转为cpp并且通过了编译和测试验证。

三份 config（`f2c_lapack.json` / `f2c_nastran95.json` / `f2c_mystran.json`）各跑一次

```bash
python3 scripts_v2/edd_loop.py allcpp --mode release -c f2c_<corpus>.json
```

**exit 0 = PASS**。判据不是 `ctest` 的"215/215 passed"，而是**语料自己的判词表**
（LAPACK 的 numerr/otherr、NASTRAN 的 132 deck golden、MYSTRAN 的 488 deck）。
`regression_test.sh` 把它们串起来，见 [`edd.md`](edd.md) 与 [`testing.md`](testing.md)。

> **并发禁令**：两个 gate 不能同时跑 —— 它们共享机器，会让时序敏感的基准
> **伪造出 DIFF**。

---

## 6. 下一步

- 想动手：去 [`01-getting-started.md`](01-getting-started.md)。
- 想懂内核：去 [`architecture/`](architecture/)。
- 想懂语料/协议：去 [`protocol.md`](protocol.md)。
- 查术语：去 [`reference/glossary.md`](reference/glossary.md)。
