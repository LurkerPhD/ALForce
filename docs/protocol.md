# 协议层（PDD）— `ALCorpora/`

> PDD = **Project-Driven Development**。这一层把真实项目规范化成**恰好两份协议**：
> 构建协议与验证协议。代码在 `ALCorpora/`（git 子模块），实现语言无关
> （`ALCorpora/CLAUDE.md:19-27`：`alcorpora/` 里任何模块不得出现语言/构建系统/项目名）。

---

## 1. 两份协议是什么

`ALCorpora/README.md:24-27`：

| 协议 | 问题 | 模式 |
|---|---|---|
| **构建协议** `protocol.json` | 这个项目**怎么被构建**？ | `alcorpora.private_protocol.Protocol` |
| **验证协议** `verification_plan.json` | 怎么知道一次运行**是对的**？ | `alcorpora.verification_plan.VerificationPlan` |

Fortran 只是这层的一个 **profile**（一个具体实例），协议本身语言无关。

---

## 2. 构建协议：`protocol.json`（compile-db 的**超集**）

### 2.1 顶层是一个 JSON 对象，不是 cc 数组

关键认知：**`protocol.json` 不是 `compile_commands.json`**。
它是一份**超集**，其中**包含**一个 compile database（`ALCorpora/CLAUDE.md:33-36`）。
写出的形状由 `Protocol.to_json()`（`alcorpora/private_protocol.py:482-508`）决定。
**每一段恒被写出**，空段显式给 `[]`/`{}`（`:483-489` 的注释）——

```jsonc
{ "protocol_version": 1,
  "capture":          { },                       // 协议从哪棵树捕获(决定 ${TREE})
  "compile_commands": [ CompileEntry, ... ],     // cc 超集:标准 4 字段 + 协议附加字段
  "generated_inputs": [ {output, command, depends}, ... ],  // 构建期生成的源
  "products":         [ Product, ... ],          // kind(archive|exe) / stems / libs / driver / command
  "build":            {flags:{optimize,policy}, module_dirs, include_dirs},
  "prepare":          [ {op, check, run}, ... ], // 幂等的一次性准备
  "own_roots":        [ str, ... ],              // 语料自有源根(区分 vendored 第三方)
  "tests":            [ {name, command:[...], working_directory?, depends?}, ... ],
  "support_files":    [ {path, content}, ... ],  // 测试运行要读的文件内容
  "comment":          "…" }
```

（字段出处：`private_protocol.py:482-508`；`Protocol.from_json` 兼容旧的**数组**形状
与裸 cc 数组，`:511-561`；`PROTOCOL_VERSION=1`，版本不符即拒，`:541-544`。）

### 2.2 `CompileEntry`：标准 cc 字段 + 协议附加

`private_protocol.py:105-143`：

| 字段 | 含义 |
|---|---|
| `directory` | 编译命令的工作目录 |
| `command` | 原始编译命令行 |
| `file` | 源文件 |
| `output` | 目标文件 |
| `arguments` | argv 形式（可选） |
| `stem` | 单元身份（见 §2.5） |
| `provides` / `uses` | 该单元提供/依赖的 module |
| `language` | `fortran` / `c` / `cpp` …（旧名 `variant` 仍被读取） |
| `preprocess` | 是否预处理 |

`as_compile_command()`（`:204-212`）只取 4 个标准字段；
`Protocol.to_cc()`（`:463-480`）是**整文件**导出，丢掉一切 cc loader 白名单之外的东西
—— 这条是"协议必须能被当 cc 用"的强制。

### 2.3 `Product`：产物

`private_protocol.py:217-269`：

- `kind`：`'archive'`（静态库）或 `'exe'`；
- `stems`：成员单元列表（**唯一**成员字段，两种 kind 通用；旧 `members`/`objects` 被合并读，`:295-304`）；
- `libs`：库**路径**（不是 stem，`:241-243`）；
- `driver`：链接驱动器（`gfortran`/`g++`/…）；
- `command`：**逐字**记录的链接行，重放时原样执行；
- `rspfiles`：`@<path>` 响应文件；
- `directory` / `output` / `shared` / `flags`。

### 2.4 `prepare`：幂等的一次性准备

`{op, check, run}`（`private_protocol.py:429`，`problems()` 会拒绝缺 `check` 或 `run`
的 op，`:583-642`）：**`check` 成立则跳过**，因而最多执行一次。

真实例（`benchmark/012-NASTRAN-95/protocol.json`）：

```json
{"op": "mis_makefile_uses_posix_delete",
 "check": "grep -q '^DELETE = rm' source/mis/Makefile",
 "run":   "sed -i 's/^DELETE = del/DELETE = rm/' source/mis/Makefile"}
```

子模块准备由项目**自己的** `.gitmodules` 派生（`git config -f` 读），
项目无法自述的（移植补丁）由 skill 经 `--prepare` 声明，声明项排在派生项**之前**
（保持"补丁先于取 submodule"的顺序）。设计见
[`../docs/project/layer3-protocol-design.md`](project/layer3-protocol-design.md) §5.3。

### 2.5 `stem`：单元身份是**扩展名无关**的

`canonical_stem()`（`private_protocol.py:88-100`）：去掉**一个**尾部扩展名，保留大小写。
所以 `SRC/isamax.f` 与 `SRC/isamax.cpp` 是**同一个** stem/单元。
跨状态表与协议的比较用 stem 的**尾键**（basename、去扩展名、小写），
因为两处是从不同的根量出来的（`scripts_v2/edd/flip.py:41-48`）。

### 2.6 真实协议抽样

| 语料 | `compile_commands` | `generated_inputs` | `products` | `tests` | `support_files` | `prepare` |
|---|---|---|---|---|---|---|
| 012-NASTRAN-95 | 1831 | 0 | 5 | 0 | 0 | 5 |
| 013-MYSTRAN | 3347 | 0 | 6 | 0 | 0 | 1 |
| 014-lapack | 6794 | 3489 | 65 | 215 | 85 | 0 |

NASTRAN `compile_commands[0]` 的**绝对 vs `${TREE}` 分工**值得看：

```json
{"directory": "${TREE}/source/mds",
 "file": "/home/…/NASTRAN-95/source/mds/bldpk.f",     // 绝对:项目自带的源,重放只读
 "output":  "${TREE}/source/mds/bldpk.o",             // ${TREE}:重放要"造"出来
 "stem": "source/mds/bldpk", "language": "fortran"}
```

---

## 3. `${TREE}`：语义与实现

**定义**在层 1：`alcorpora/tree_anchor.py` —— `TREE = '${TREE}'`（`:21`），
`expand_tree()`（`:55-84`），`escape_tree()`（`:87-122`）。

### 3.1 语义（一句话）

> **`${TREE}` = 重放（replay）必须"造"出来的东西**（生成的源、产物、工作目录）——
> 它跟着协议走；
> **绝对路径 = 重放只"读"的东西**（项目自带的源、第三方库）。

`$` 是保留字符：`$$` 是字面美元号，**裸 `$` 被拒**（`check_tree_invariant`，`:28-52`）。
这就是 `problems()` 里 "bare-`$` invariant on paths" 那条。

### 3.2 在哪里被替换

| 消费者 | 位置 | 行为 |
|---|---|---|
| 重放生成器（写 CMakeLists） | `alcorpora/flat_cmake.py:523-535` `_expand()` | `expand_tree(text, tree)`；**残留 `${...}` 一律拒绝**（CMake 会当自己的空变量） |
| §A 自证 | `alcorpora/onboard/selfcheck.py:218-229` | 展开 `generated_inputs[].output` / `products[].output` 后从镜像里删；**只有落在 `scratch` 内**才删（绝对路径=捕获树，不动） |
| cc 读取器（层 1） | `alcorpora/compile_commands.py:74-93` `_tree_expand()` | `tree_root is None` 时**拒绝**，不做相对解析 |
| 验证计划 | `alcorpora/verify/reference.py:59-61`（`_spell_dir`）、`suite.py:134-220` | `${TREE}` = **捕获树** |
| CLI | `alcorpora/verify/cli.py:58-70` `--tree` | 指定本次运行 `${TREE}` 的含义 |

### 3.3 `${TREE}` 到底指哪棵树

由 `alcorpora/onboard/extract.py:1829-1881` `infer_tree_root` 决定：
ninja 构建下是**构建树**，若该根导致 stem 冲突则**上移一层**。
**消费者不得自行重推**（`extract.py:1615-1620`）。

**已实证的两面**（layer3 设计 §5.2）：抽取器的推断是**对的**；
事故出在**调用方** `--tree-root` 多/少一层 —— 外源构建下 `--tree-root` 指到
源码 checkout 而非 `build/`，`${TREE}` 错一层，**3489 个生成源**重定根到不存在的位置。

---

## 4. `@{objects}`：链接行的占位符

**问题**：一个 product 的链接命令里，成员目标文件的拼写是**捕获期**的
（如 `isamax.f.o`）。当一个成员从 Fortran 换成 C++，它应变成 `isamax.cpp.o`。
若把捕获期的对象拼写写死在命令里，换语言后就失效。

**解决**：

- **定义**：`_OBJECTS_PLACEHOLDER = '@{objects}'`（`alcorpora/flat_cmake.py:645`，
  解释在 `:638-644`）。
- **生产**：`alcorpora/onboard/extract.py:931-969` `_abstract_objects()` ——
  把成员对象操作数替换成**一个** `@{objects}` token，保留记录的 `stems` 顺序；
  在构造每个 product 的 `command` 时调用（`extract.py:1029-1032`）。
- **消费**：`alcorpora/flat_cmake.py:648-695` `_product_command()` ——
  从协议**选中**的单元展开 `@{objects}`（`:674-685`），
  所以**换了语言的单元贡献它的新对象名**。当成员被转换时还会换掉链接驱动器
  （`_relink_with_cxx_driver`，`:698-729`）。

真实例（`benchmark/014-lapack/protocol.json`，product `test_wq_zrwork`）：

```
": && …gfortran-13 -O2 -DNDEBUG -O2 @{objects} -o '${TREE}/build/bin/test_wq_zrwork' … && :"
```

**这条教训值得记住**（对应 memory：*a link command names the capture build's objects*）：
`link` 命令里的对象操作数是**捕获期拼写**；
单元换语言后失效 —— 所以要抽象成 `@{objects}`，由重放期按选中集展开。

---

## 5. 验证协议：`verification_plan.json`

字段在 `alcorpora/verification_plan.py:240-274`，`PLAN_VERSION=1`（`:52`）。
段：`plan_version, target, protocol, cases, inputs, staging, run, produced, golden,
assertions, chains, report, summary, provenance, comment`。

### 5.1 `target`：product 还是 tree（两种）

`verification_plan.py:86-122`：

| `kind` | 含义 | 解析 |
|---|---|---|
| `product` | 成员就是**一个**产物（一个 exe） | `resolve_product`（`verify/reference.py:65-93`）在 `target.dirs` 里找**同名文件**，**多于一个命中就拒**；默认候选 `{tree}/bin`, `{tree}/curr/bin` |
| `tree` | 成员**不是一个**产物（库 + 214 个 driver） | `resolve_tree`（`:96-113`）找含 `CTestTestfile.cmake` 的候选；默认 `{tree}/build`, `{tree}` |

三语料正好覆盖两种：

| 语料 | `target.kind` | `cases.kind` | `run.kind` | `golden.source` | `assertions` |
|---|---|---|---|---|---|
| NASTRAN | `product` (`nastran.exe`) | `one_per_dir` | `process` | `reference_run` | `artifact` + `text_lockstep` |
| MYSTRAN | `product` (`mystran`) | `case_list` | `process` | `reference_run` | `artifact` + `field_assertion` |
| LAPACK | `tree` | `build_system_tests` | `suite` | `none`（自证，带 stamp） | `self_report` ×2 |

### 5.2 其余段

- **`run`**（`:125-170`）：`kind 'process'|'suite'`，`argv/cwd/jobs/exit_accept/case_timeout_s`。
  一个 `suite` 里绑定 `{jobs}` 就必须声明 `run.jobs`（`_run_problems`，`:497-519`）。
- **`golden`**（`:173-203`）：`reference_run` 的 `root` **必须是运行输出根**
  （`{origin}` 或 `{results}`），**绝不能是 `${TREE}`**（项目自带的输出）——
  `_reference_run_under_a_run_root`（`:594-628`）强制。`source:none` 必须带 `stamp`。
  三语料里 NASTRAN/MYSTRAN 用 `reference_run`，LAPACK 用 `none`（自证）。
- **`assertions`**（`:214-237`）：种类 `artifact / text_lockstep / field_assertion /
  metric / self_report / suite`；`_ASSERTION_KEYS` 白名单每个 kind 读哪些键，
  **拒收未读的键**。
- **`staging`** ops（`verify/suite.py:695-737` `apply_staging`）：
  `env / mkdir / symlink / alias / substitute`（**封闭词汇表**）；
  `inputs.from` 是 `input_only` 或 `case_dir`。
- **`chains`**：重启链，`order`（谁在谁前）+ `carry`（把哪个 artifact 递下去）。
  NASTRAN 有 19 个重启链成员 —— 这是 `TOTAL` 从 129 变 132 的原因之一
  （`AGENTS.md` "Why the number moved off 129"）。
- **`summary`**：`require_zero` + `require_min`。
  **没有 `require_min` 的 plan 会被拒**（`AGENTS.md`：
  "a run with no checks behind it must not read as clean"）——非空洞性在这里。

### 5.3 比较规则住在断言里

`drop`（黑名单行）/ `keep`（白名单行）/ `mask`（行内 `(regex, replacement)`）
/ `rtol` / `atol` 都在断言的键里。实现 `alcorpora/verify/compare.py`：
`normalize`（`:47-95`）、`numclose`（`:98-131`）、`lockstep`（`:134-165`）、
列模型 `field_lockstep`（`:168-350`）。

---

## 6. §A / §B：两份协议各自怎么"自证"

### §A — 抽取后**重放构建协议**来证明它

`alcorpora/onboard/selfcheck.py` 的 `self_check()`（`:184-269`）：

1. 把树镜像到 scratch（`_mirror`，`:158-181`）；
2. 从镜像里**删掉**协议声明的 `generated_inputs` 与 `products`
   （那些本就该被"造"出来，`:218-229`）；
3. `flat_cmake(protocol, tree=scratch)`（`:235`）生成 CMakeLists；
4. cmake + ninja build（`:239-248`）；
5. 把每个 product 的**已定义符号**（`_defined_symbols`，用
   `nm -g --defined-only --format=posix`，`:114-151`）与参考树比对（`:251-268`）。

`report.ok = built and not missed and not differing and compared > 0`（`:267-268`）。
驱动入口 `extract_and_prove`（`extract.py:1776-1796`）/ `_prove`（`:1799-1826`），
失败抛 `ExtractionError`。

> **现状**：README §A 列了 4 项检查，今天只落地了第 1 项（`README.md:340-341`）。

### §B — **运行验证协议**

`alcorpora/verify/suite.py`：`run()`（`:975-1088`）→ `discover`（`:469`）→
按 case 或 suite 执行 → `_finish`（`:1153-1184`）→ `_meets`（`:1207-1226`）。
CLI 在 `alcorpora/verify/cli.py`（`main`，`:110-167`，exit 0/1/2）。

**golden/origin 是"造"的，不是"借"的**：`ensure_reference`（`suite.py:1294-1344`）
把参考实例**跑一遍同一份 plan**；`origin_ready`（`:1264-1282`）要求每个 case 的
golden 就位（或 `none`-stamp）。

**§B 跑两遍**：一遍参考构建、一遍重放构建，两个判词必须一致
（`README.md:152-154`；不一致视为工具缺口，`admit.py:477-479`）。

### "自证"是什么

自证 = 语料的 driver **自己打印判词表**（LAPACK）。此时
`golden.source: none` + 一个 stamp，由 `self_report` 断言判定
（`suite.py:282-359` `check_self_reports`）。这就是为什么 LAPACK 的 gate
**不看 `ctest` 的 "215/215 passed"** —— 一个打印 `Error in DLAEXC: RMAX = 0.450D+16`
的 driver **照样 exit 0**（`regression_test.sh:13-28` 明写）。
判官是 driver 表里的 `numerr`/`otherr`。

---

## 7. CLI 工作流：`admit.py` 与 `bench.py`

### `bench.py` — 工具总入口（原子 op）

派发表 `bench.py:477-489`：`extract, capture, cases, fetch, tree, wipe, plan,
verify, evidence, row, admit`。关键几个：

| 子命令 | 行为 |
|---|---|
| `cmd_extract`（`:324-358`） | `extract_and_prove`，存协议 |
| `cmd_capture`（`:361-424`） | `capture_verification`，**拒收不可执行的 plan** |
| `cmd_plan`（`:223-259`） | 校验 plan + 统计 drop/keep/mask |
| `cmd_verify`（`:262-281`） | 委托 `python3 -m alcorpora.verify.cli` |
| `cmd_evidence`（`:284-296`） | 委托 `alcorpora.volatiles` |
| `cmd_wipe`（`:153-202`） | git 管的 → 恢复到 HEAD（含子模块）；其余删 |

### `admit.py` — 入库流程

`main`（`admit.py:674-775`）**首次入库**：取下一个编号（`:734`）→
`fetch` 源到 `benchmark/<NNN>-<name>/<name>` → `_native_with_seams`（P5–P6）→
`_prove_with_seams`（P7–P12）→ `record_row`。**fetch 失败会删掉空目标目录**，
避免浪费一个编号（`:743-753`）。

`_readmit`（`:778-830`）：对已在 `benchmark/` 里的项目重走同流程，
但先 `_clear_previous_build`（`:833-873`），且**失败时绝不覆盖已有行**（`:808-829`）。

**Seams**（"接缝"）：当一步失败时，admit 会问一个**类型化的问题**，由 agent 回答。
种类 `seams.KINDS = (native_commands, prepare_ops, facts, declaration, protocol_gap)`
（`alcorpora/seams.py:45-46`）；映射 `_SEAM_FOR_STEP`（`admit.py:483-487`）。
**§A 失败与重放 §B 失败没有 seam** —— 那是工具缺口。

---

## 8. 语料知识怎么持久化

**三处**，且**故意不放在外部的 `facts_<corpus>.json` 兜底里**（`ALCorpora/CLAUDE.md:31-32`）：

1. **构建协议 `protocol.json` 内**：`prepare`、`own_roots`、`tests`、
   `support_files`、`generated_inputs`、`build`（optimize/policy/module_dirs/include_dirs）。
2. **验证协议 `verification_plan.json` 内**：`cases/inputs/staging/produced/golden/
   assertions/chains/summary/provenance`。
3. **项目源旁边**（由调用方/skill 提供，**不搜索**）：`facts.json` 与 `declaration.json`
   （`admit.py:438-467`）。回归配方在 **benchmark 目录之外**：
   `ALCorpora/.corpus-012/`（`declaration.json`/`facts.json`/`native-verify.sh`/
   `prepare-ops.json`）、`ALCorpora/.corpus-013/declaration.json`，
   由 `ALCorpora/readmit_012_013.sh` 驱动。

**方向**（layer3 设计 §4 的"自包含原则"）：
一个合法语料是**自包含**的 —— 构建/验证所需信息**没有不能从项目中获取的**。
所以 `facts_<corpus>.json` 这类外部声明**原则上不该存在**；
"抽不出来"应视为**抽取器缺口**，而非回退为人工声明。

---

## 9. 语料目录与既有 config

- 语料在 `ALCorpora/benchmark/<NNN>-<name>/`，含检出 + `protocol.json` +
  `verification_plan.json`（+ `origin_release/`、`benchmark_results/`）。
- `benchmark/benchmark.csv` 列 001–019 共 19 个项目（全 PASS）；
  本机只 materialize 了 001–005 与 012–014。
- **主仓如何消费**：`f2c_<corpus>.json` 把协议路径 + `tree_root`/`target_dir` 等
  **部署事实**接上（见 [`edd.md`](edd.md)）。协议本身**不进 git**
  （机器相关，含捕获机绝对路径，由 skill 重新生成）。
- **归档目录**：`benchmarks/history/`；`benchmarks.bak/` 是 gitignore 的本地备份
  （`*.bak`），不参与流程。

---

## 10. 待确认

- `capture` 段在 schema 里是 load-bearing 的（`private_protocol.py:415-421`），
  但**所有三份已提交协议里它都是 `{}`**：`extract_protocol` 会设
  `proto.capture = {"tree":…, "layout":…}`（`extract.py:1621-1625`），
  而 `extract_and_prove`（`admit`/`fetch` 路径，`extract.py:1776-1796`）
  只调 `_read`、**从不设 capture**。这是 bug 还是有意，未见任何说明。
- `benchmark/benchmark.csv` 有 19 行，但本机只有 8 个目录 materialize；
  `ALCorpora/CLAUDE.md:47,98` 提到的 `regress.sh` 在仓库里找不到（推测 gitignore）。
