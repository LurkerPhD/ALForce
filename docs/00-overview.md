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
| `/home/lurker/deepf2c`（主仓）             | 编译器内核 + EDD/TDD 引擎  | `src/`（42-pass 管线）、`scripts_v2/`（EDD 引擎）、`tests/`（case 集）                        |
| `/home/lurker/deepf2c/ALCorpora`（子模块） | **PDD 层**，语言无关 | `alcorpora/`（协议抽取消）、`benchmark/<NNN>-<name>/`（语料 + 协议）、`admit.py`/`bench.py` |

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

## 4. 一张数据流图

```
   真实 Fortran 项目 (NASTRAN-95 / MYSTRAN / LAPACK / …)
        │
        │  ① PDD: admit.py / bench.py 先"真跑一遍",再抽协议
        ▼
   protocol.json + verification_plan.json          [ALCorpora/benchmark/<NNN>-<name>/]
        │
        │  ② 部署: f2c_<corpus>.json 把协议 + 本机事实(tree_root/target_dir/…)
        │         交给 EDD 引擎
        ▼
   edd_loop.py allcpp -c f2c_<corpus>.json         ← 这是"验收门禁"
        │
        │  ③ EDD: 逐 stem 转换/二分法取集合转换 → build → benchmark
        │     每个 stem 用 flip 决定"这次构建取 .f 还是 .cpp"
        ▼
   ┌──────────────── 失败 ────────────────┐
   │  stem 编译失败 / 基准 DIFF / TIMEOUT    │
   │        │                              │
   │        │  ④ EDD --fix: error-to-test   │
   │        ▼                              │
   │  最小复现 tests/gap_<cause>.f          │  ← 必须是"当前转译器生成的 Cpp 会 FAIL、
   │        │                                 原 Fortran 能正确跑"的用例
   │        │  ⑤ 注册 todo_v2.yml (open)     │
   │        ▼                              │
   │  tdd_loop.py  (TDD: 改 src/)          │
   │        │                              │
   │        │  ⑥ 改 src/ → test.py run 全绿  │
   │        ▼                              │
   │  commit: fix: <id> — <reason>         │
   │        │                              │
   │        │  ⑦ reconvert (src/ 变了)      │
   └────────┴──────────────► 回到 ③ 重测
        │
        │  ⑧ 全部 stem PASS → gate exit 0
        ▼
   更强的转译器 ──► 回到 ①,引入下一个语料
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
> **伪造出 DIFF**（`run_gate_all.sh:1-4` 明写）。

---

## 6. 下一步

- 想动手：去 [`01-getting-started.md`](01-getting-started.md)。
- 想懂内核：去 [`architecture/`](architecture/)。
- 想懂语料/协议：去 [`protocol.md`](protocol.md)。
- 查术语：去 [`reference/glossary.md`](reference/glossary.md)。
