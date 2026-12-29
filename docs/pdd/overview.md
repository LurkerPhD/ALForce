# PDD 层 `alcorpora` 包 — 逐行级开发设计文档

本文的读者是**完全不了解本项目**的 agent。它描述 ALForce 的 PDD（Project-Driven
Development）层核心包 `<repo>/ALCorpora/alcorpora/`：一个纯 Python、
不依赖 Fortran/C++ 工具链的库，职责是**把一个真实工程变成两份可重放的数据**
（build protocol + verification protocol），并**执行**后者给出裁决。

下文所有路径以**仓库根** `<repo>/` 为起点（例如
`ALCorpora/alcorpora/tree_anchor.py`）。所有论断附 `相对路径:行号`。

> **调研纪律声明**：本文只依据代码本身。docstring / 注释可能 stale——它们被用来
> **定位**，但不作为事实依据。凡只有注释支撑、代码无法自证的结论，本文显式标注
> 「注释云云，代码未证实」。

---

## 目录

1. [包总体：模块清单、职责、依赖方向](#1-包总体模块清单职责依赖方向)
2. [`tree_anchor.py` — 两仓接缝 `${TREE}`](#2-tree_anchorpy--两仓接缝tree)
3. [`compile_commands.py` — 标准编译数据库读取](#3-compile_commandspy--标准编译数据库读取)
4. [`flat_cmake.py` — 协议 → 一个可重放的扁平构建](#4-flat_cmakepy--协议--一个可重放的扁平构建)
5. [`seams.py` — 需要判断的四件事，作为类型化契约](#5-seamspy--需要判断的四件事作为类型化契约)
6. [`volatiles.py` — 哪些行是「易变」的](#6-volatilespy--哪些行是易变的)
7. [`verification_plan.py` — 验收计划的 schema 与语义](#7-verification_planpy--验收计划的-schema-与语义)
8. [`private_protocol.py` — 构建协议（private protocol）](#8-private_protocolpy--构建协议private-protocol)
9. [`agent.py` — 子模块侧的 agent 抽象](#9-agentpy--子模块侧的-agent-抽象)
10. [`data/` 目录](#10-data-目录)
11. [消费侧：`onboard/`、`verify/` 与主仓如何执行 plan](#11-消费侧onboardverify-与主仓如何执行-plan)

---

## 0. 代码状态快照

本文依据的源码规模（`wc -l`，2026-10-05 工作树）：

| 文件 | 行数 | 文件 | 行数 |
|---|---|---|---|
| `alcorpora/__init__.py` | **0** | `alcorpora/volatiles.py` | 513 |
| `alcorpora/agent.py` | 140 | `alcorpora/verification_plan.py` | 665 |
| `alcorpora/compile_commands.py` | 214 | `alcorpora/private_protocol.py` | 642 |
| `alcorpora/flat_cmake.py` | 981 | `alcorpora/output_layout.py` | 204 |
| `alcorpora/seams.py` | 270 | `alcorpora/tree_anchor.py` | 127 |
| `alcorpora/onboard/extract.py` | 2892 | `alcorpora/onboard/make_extract.py` | 613 |
| `alcorpora/onboard/selfcheck.py` | 283 | `alcorpora/verify/suite.py` | 1351 |
| `alcorpora/verify/reference.py` | 453 | `alcorpora/verify/compare.py` | 351 |
| `alcorpora/verify/cli.py` | 171 | `alcorpora/verify/log.py` | 243 |
| `alcorpora/verify/counts.py` | 105 | | |

`alcorpora/__init__.py`、`alcorpora/onboard/__init__.py`、`alcorpora/verify/__init__.py`
**都是 0 字节空文件**——包不定义任何「公共 API 导出」。使用者一律以完整模块路径
import（如 `from alcorpora.private_protocol import Protocol`），没有 `import alcorpora`
这一层门面。

---

## 1. 包总体：PDD 准入到增量混编验证闭环（L3）

```mermaid
flowchart LR
    subgraph ADMIT["1. PDD 语料准入 (ALCorpora/admit.py + onboard/)"]
        RAW["真实 Fortran 工程检出"]
        SEAM["seams.py + agent.py\n5 类类型化判断契约\nnative_commands / prepare_ops\nfacts / declaration / protocol_gap"]
        EXT["onboard/extract.py + make_extract.py\n+ selfcheck.py\n捕获编译命令与链接产物"]
        VOL["volatiles.py (capture_twice)\n时钟移位双跑测出易变行 shape"]
        RAW --> SEAM --> EXT --> VOL
    end

    subgraph ART["2. 两份机器无关协议产物 (TREE 占位符锚定)"]
        PROTO["protocol.json\n(private_protocol.py)\ncompile_commands 超集\nunits / products / tests / generated_inputs"]
        VPLAN["verification_plan.json\n(verification_plan.py)\ncases / staging / run / golden\nassertions / chains / summary"]
    end

    subgraph BUILD["3. 增量混编构建 (主仓 EDD + alcorpora/flat_cmake.py)"]
        PARSE["build_plan.py + tree_anchor.py\nexpand_tree() 绑定本机目录"]
        FLIP["edd/flip.py\nreconcile_state() 模块闭包降级\nselect(): stem 选 .f.o 或 .cpp.o"]
        CMAKE["flat_cmake.py\n生成扁平 CMakeLists.txt + .rsp\nadd_custom_command + C++ 重链 + CTest 注册"]
        PARSE --> FLIP --> CMAKE
    end

    subgraph VERIFY["4. CTest / 基准裁决闭环 (alcorpora/verify/)"]
        REF["verify/reference.py\nrun_benchmark_suite()"]
        SUITE["verify/suite.py + compare.py\n按 plan 执行 process/ctest 套件\n重启链目录隔离 + 数值容差/锁步比对"]
        VERDICT["裁决输出\nPASS / DIFF / CRASHED / TIMEOUT / SLOW"]
        REF --> SUITE --> VERDICT
    end

    EXT --> PROTO
    VOL --> VPLAN
    PROTO --> PARSE
    VPLAN --> REF
    CMAKE -->|"产物二进制 / 构建树"| REF
    VERDICT -.->|"失败回灌 EDD FixWorkflow"| FLIP
```

### 1.1 每个模块一句话职责

| 模块 | 一句话职责 |
|---|---|
| `tree_anchor.py` | 定义 `${TREE}` 占位符及其展开/转义，是「协议可重放」的根机制。 |
| `compile_commands.py` | 把标准 `compile_commands.json`（或协议里的同名元素）解析成 `CompileCommand` 列表，只抽 Fortran 条目与 f2c 关心的 flag。 |
| `private_protocol.py` | **核心数据模型**：`Protocol` / `CompileEntry` / `Product`，以及 stem 身份 `canonical_stem`、`${TREE}` 重导出、序列化、合法性检查 `problems()`。 |
| `flat_cmake.py` | 把 `Protocol` 渲染成**一个**扁平 `CMakeLists.txt`（全 `add_custom_command`，逐字重放记录的命令）并写出 response 文件。 |
| `output_layout.py` | 源文件 → 输出目录的唯一规则（相对其所属树的根），以及 `benchmark_results` / `.work` 两个保留目录名。 |
| `seams.py` | 定义 5 种需要判断的输入（`native_commands` / `prepare_ops` / `facts` / `declaration` / `protocol_gap`）为**类型化契约**，以及答案的解析与校验。 |
| `agent.py` | 在一次 seam 处调用 agent，并把它的回答当作**数据**（可缓存、可落盘、可校验）。 |
| `volatiles.py` | 用「跑两次取差」**测量**哪些行易变，产出 shape 证据，并核对 plan 已声明的覆盖。 |
| `verification_plan.py` | `verification_plan.json` 的数据模型 + 完整性权威 `problems()`（验收计划的 schema）。 |
| `onboard/` | 抽取器：从**已有的构建树**读出 `Protocol` 与 `verification_plan.json`。 |
| `verify/` | 执行器：把 plan 跑起来、按 plan 的规则裁决。 |

### 1.2 包内依赖方向（由实际 import 扫描得出）

```mermaid
flowchart TB
    ANCHOR["tree_anchor.py (L0)\nTREE 占位符 / 两仓共享接缝"]
    SEAMS["seams.py (L0)\n5 类类型化契约"]
    PP["private_protocol.py (L1)\nProtocol / CompileEntry / Product"]
    VP["verification_plan.py (L1)\nVerificationPlan Schema"]
    FC["flat_cmake.py (L2)\n扁平 CMakeLists.txt 渲染"]
    CC["compile_commands.py (L2)\n编译数据库解析"]
    OL["output_layout.py (L2)\n输出目录映射"]
    AG["agent.py (L2)\nSeam Agent 缓存调用"]
    VOL["volatiles.py (L2)\n双跑易变行测量"]
    ONB["onboard/ (L3)\nextract.py <-> make_extract.py -> selfcheck.py"]
    VER["verify/ (L3)\ncli.py -> reference.py -> suite.py -> compare.py"]

    PP --> ANCHOR
    VP --> PP
    FC --> PP
    CC --> ANCHOR
    OL --> CC
    AG --> SEAMS
    VOL --> VP
    ONB --> PP
    ONB --> OL
    ONB --> FC
    VER --> VP
    VER --> PP
    VER --> OL
```

按层的文字描述（箭头 =「依赖」）：

- **L0 叶子**：`tree_anchor`（只依赖 `pathlib`）、`seams`（只依赖 `json`/`dataclasses`）。
- **L1 数据模型**：`private_protocol → tree_anchor`；
  `verification_plan → private_protocol`（只用 `TREE`/`check_tree_invariant`）。
- **L2 生产**：`flat_cmake → private_protocol`；`compile_commands → tree_anchor`；
  `output_layout → compile_commands`（惰性 import，见 `output_layout.py:155`）。
- **L2 判断**：`agent → seams`；`volatiles → verification_plan` + `verify.{compare,cli}`（惰性）。
- **L3 抽取**：`onboard/extract → {output_layout, private_protocol, make_extract, selfcheck}`；
  `onboard/make_extract → {private_protocol, extract}`（与 `extract` **双向**，
  `make_extract.py:29` 反向 import `extract` 的 `ExtractionError/_absolutise_paths`）。
- **L3 执行**：`verify/cli → {verification_plan, reference, suite}`；
  `verify/reference → {private_protocol, output_layout, verification_plan, counts, log, suite}`。

**没有循环层依赖违反**（AGENTS.md 的规则针对 `src/`，此处是 `alcorpora/`，但方向同样自洽）：
`private_protocol` 从不 import `flat_cmake`，`verification_plan` 从不 import 执行器
`verify/`。`output_layout` 与 `volatiles` 的 import 是**函数内惰性**的，用于打断
潜在环。

---

## 2. `tree_anchor.py` — 两仓接缝 `${TREE}`

这是**主仓和 `ALCorpora` 之间唯一的共享代码接缝**：主仓
`src/compile_commands.py:17` 直接 `from alcorpora.tree_anchor import TREE, expand_tree`。
`private_protocol.py:57` 也把这里的名字**重导出**给包内其他消费者。

### 2.1 为什么占位符定义在「转译器」这一侧

`tree_anchor.py:1-9` 的模块 docstring 说明：协议（layer 2）与转译器（layer 1）都需要
它，所以定义在最底层，避免 layer 1 反向依赖 layer 2。这是**设计意图陈述**；
代码事实是——`tree_anchor` 确实只依赖 `pathlib`，无任何包内 import。

### 2.2 `TREE` 常量

`tree_anchor.py:21`：

```python
TREE = '${TREE}'
```

语义（`tree_anchor.py:15-20` 注释云云）：它是「本次构建被捕获时所在的那棵树」的
占位符。**代码证据**：`compile_commands._tree_expand`（`compile_commands.py:74-93`）
在 `TREE in text` 且 `tree_root is None` 时**抛 `ValueError`**（`compile_commands.py:86-92`），
即「没人说 `${TREE}` 是什么」时拒绝解析，而不是当作相对路径——这是行为上的事实，
不是注释承诺。

### 2.3 模板语法总表

`$` 是**保留字符**。三种合法/非法写法的完整规则：

| 写法 | 含义 | `check_tree_invariant` | `expand_tree` | `escape_tree` |
|---|---|---|---|---|
| `${TREE}` | 「捕获树」的绝对路径 | 合法 | 替换为 `tree` 参数值 | 把 `tree` 前缀处替换回 `${TREE}` |
| `$$` | 一个字面 `$` | 合法 | 产生一个 `$` | **原样保留** `$$` |
| 裸 `$`（其他任何 `$`） | 非法 | 返回一段理由字符串 | 抛 `ProtocolError` | 产生 `$$`（转义） |

### 2.4 `check_tree_invariant(text) -> str | None`

`tree_anchor.py:28-52`。合法返回 `None`，非法返回**原因字符串**（不是 raise）。

**逐字符扫描**，不是正则（`tree_anchor.py:35-38` 注释云云，代码确实是 `while i < len(text)`
循环，见 `tree_anchor.py:39-52`）。规则：

1. 非 `$` 字符：`i += 1`（`tree_anchor.py:41-43`）。
2. `text[i:i+2] == '$$'`：跳过 2（`tree_anchor.py:44-46`）。
3. `text[i:i+len(TREE)] == TREE`：跳过 6（`tree_anchor.py:47-49`）。
4. 否则：返回理由（`tree_anchor.py:50-51`）。

第 2 步**先于**第 3 步，这是 `$$` 能被识别的前提；注释解释正则会误判 `a$$b`
（`tree_anchor.py:36-38`）。

> 注意一个**未加校验的边界**：`${TREEx}` 会命中第 3 步（前 6 字符是 `${TREE}`），
> 余下的 `x}` 被当作普通文本。即占位符允许**紧邻后续文本**（这是 `${TREE}/path`
> 能工作的机制），代码未对「`${` 后接一个不是 `TREE` 的词」做额外拒绝。

### 2.5 `expand_tree(text, tree) -> str`

`tree_anchor.py:55-84`。**展开规则逐条**：

1. 先调用 `check_tree_invariant`；失败则 `raise ProtocolError`（`tree_anchor.py:69-71`）。
2. **单趟、从左到右**（`tree_anchor.py:56-58` 注释云云；代码是单 `while` 循环，
   `tree_anchor.py:74-84`）。**单趟是关键**：由 `tree` 参数值引入的 `$` **不会被再扫描**
   成另一个占位符。
3. 遇 `$$` → 输出 `$`，`i += 2`（`tree_anchor.py:75-77`）。
4. 遇 `${TREE}` → 输出 `str(tree)`，`i += len(TREE)`（`tree_anchor.py:78-80`）。
5. 其余字符逐个复制（`tree_anchor.py:81-83`）。

**「拒绝而非透传」**（`tree_anchor.py:61-67` 注释云云；行为由第 1 步的 raise 保证）：
裸 `$` 若被透传，会到达 shell/构建系统被当成**它们的**变量并展开为空，路径静默丢根。

### 2.6 `escape_tree(text, tree=None)` / `capture_tree(text, tree)`

`escape_tree` 是 `expand_tree` 的**逆**（`tree_anchor.py:87-122`）；`capture_tree` 是
`escape_tree` 的具名别名（`tree_anchor.py:125-127`）。

**逐规则**：

1. `tree is None` 或去尾斜杠后为空 → **只做** `text.replace('$', '$$')`
   （`tree_anchor.py:98-102`）。
2. 扫描时**先跳过已有的 `$$` 对**（`tree_anchor.py:106-109`）。
3. `text.startswith(prefix, i)` 且**后一个字符是末尾或 `/`** → 输出 `${TREE}`
   （`tree_anchor.py:110-115`）。这就是「**整路径分量**匹配」：`/treehouse`、
   `/tree/xyz` 不会被误替换为 `/tree` 的占位符。
4. 遇到不属于 `$$`、也不属于前缀的 `$` → 输出 `$$`（`tree_anchor.py:116-119`）。
5. 其余字符复制。

**与 `expand_tree` 的不对称**：`escape_tree` **不调用** `check_tree_invariant`，
也不校验 `tree` 是否为绝对路径。它只保证「转义后无裸 `$`」。

**这一对函数解决的问题**（`tree_anchor.py:89-96` 注释云云，机制可由调用点证实）：
一条**逐字记录**的命令会带着「捕获它那棵树」的绝对路径；若不重写，在新树里生成的
构建会把产物写回旧树。捕获时用 `escape_tree` 把树前缀折叠成 `${TREE}`，重放时用
`expand_tree` 展开成新树。

---

## 3. `compile_commands.py` — 标准编译数据库读取

### 3.1 与主仓 `src/compile_commands.py` 的关系

**两份独立副本，不是委托。** 事实：

- 主仓 `src/compile_commands.py:17` 只 import `alcorpora.tree_anchor` 的
  `TREE`/`expand_tree`；它**不** import `alcorpora.compile_commands`。
- `alcorpora/compile_commands.py` 在**主仓中无任何 import 点**（主仓对 `alcorpora`
  的 import 里没有 `alcorpora.compile_commands`）。
- 两者是同一解析器的两份拷贝，差异仅在 docstring 里的项目名和 `_entries_of` 的函数体
  （主仓版用两个 `if`，本包版用 `for key in ('compile_commands', 'compilation')` 循环，
  `compile_commands.py:110-115`）。
- 唯一**共享**的是 `TREE`/`expand_tree`。

> **待确认**：这种重复是否有意为之；代码本身未给出「为何不共享」的判据。

### 3.2 常量

- `FORTRAN_EXTS`（`compile_commands.py:19-20`）：14 个后缀，同时含小写与大写
  （`.f/.F`、`.f90/.F90` …）。匹配在 `compile_commands.py:157` 用 `file.suffix not in
  FORTRAN_EXTS`，**大小写敏感**。

### 3.3 `FileCompileFlags`（`compile_commands.py:23-55`）

单个文件的编译 flag，字段表：

| 字段 | 类型 | 默认 | 来源 flag（`compile_commands.py:174-204`） |
|---|---|---|---|
| `compiler` | `str` | `"gfortran"` | `args[0]` 经 `_compiler_from_argv0` |
| `int_width` | `int` | `4` | `-i8`/`-fdefault-integer-8`→8；`-i4`/`-fdefault-integer-4`→4 |
| `real_width` | `int` | `4` | `-r8`/`-fdefault-real-8`→8；`-r4`/`-fdefault-real-4`→4 |
| `fno_automatic` | `bool` | `False` | `-fno-automatic`/`-save`→True；`-fautomatic`→False |
| `finit_local_zero` | `bool` | `False` | `-finit-local-zero` |
| `fixed_format` | `bool \| None` | `None` | `-ffixed-form`/`-fixed`→True；`-ffree-form`/`-free`→False |
| `include_dirs` | `list[str]` | `[]` | `-I<dir>`（粘连）或 `-I <dir>`（分离） |

- `as_dict()`（`compile_commands.py:34-43`）/ `from_dict()`（`compile_commands.py:45-55`）互为逆。
- **flag 扫描顺序敏感，后来的覆盖先前的**（`compile_commands.py:172-173`），与
  gfortran/ifort 重复选项语义一致。
- `-I` 的两种拼写都处理（`compile_commands.py:195-203`）；分离拼写 `-I x` 会
  `i += 1` 吞掉操作数（`compile_commands.py:199-200`）。
- `_compiler_from_argv0`（`compile_commands.py:65-71`）：basename 含 `ifort`/`ifx` → `'ifort'`，
  含 `gfortran` → `'gfortran'`，**否则默认 `'gfortran'`**（`compile_commands.py:71`）。

### 3.4 `CompileCommand`（`compile_commands.py:58-62`）

```python
@dataclass
class CompileCommand:
    file: Path
    directory: Path
    flags: FileCompileFlags
```

三个字段；`file`/`directory` 在 `parse_compile_commands` 里被 `.resolve()`
（`compile_commands.py:206-208`），所以是绝对路径。**没有 `output` 字段**——
这是与 `private_protocol.CompileEntry` 的主要区别（后者有 `output`）。

### 3.5 `_tree_expand(text, tree_root, path) -> str`（`compile_commands.py:74-93`）

- `TREE not in text` → 原样返回（`compile_commands.py:84-85`）。
- `tree_root is None` 且文本里有 `${TREE}` → **抛 `ValueError`**（`compile_commands.py:86-92`）。
- 否则 `expand_tree(text, tree_root)`（`compile_commands.py:93`）。

### 3.6 `_entries_of(data) -> list`（`compile_commands.py:96-120`）

接受**两种形状**，这就是「一个读取器」的关键：

1. `list` → 标准 `compile_commands.json` 的裸数组（`compile_commands.py:108-109`）。
2. `dict` → 依次尝试 `data['compile_commands']`、再 `data['compilation']`
   （后者是前者的旧名，`compile_commands.py:110-115`）。
3. dict 里两者都不是 list → 抛 `ValueError`（`compile_commands.py:116-118`）。
4. 其他类型 → 抛 `ValueError`（`compile_commands.py:119-120`）。

注释称「在前后端归一化不一致时，discover 步骤重解析原始文件会死在 object 的键上」
（`compile_commands.py:104-107`），这是**动机**，代码事实是它确实同时接受两种形状。

### 3.7 `parse_compile_commands(path, *, tree_root=None) -> list[CompileCommand]`

`compile_commands.py:123-209`。逐条目流程：

1. `json.loads(path.read_text(...))` → `_entries_of`（`compile_commands.py:144`）。
2. 无 `file` 的条目跳过（`compile_commands.py:147-149`）。
3. `directory` 经 `_tree_expand`；非绝对则相对 `path.resolve().parent`
   （`compile_commands.py:150-153`）。
4. `file` 经 `_tree_expand`；非绝对则**相对 `directory`**
   （`compile_commands.py:154-156`）。
5. `file.suffix not in FORTRAN_EXTS` → **跳过**（只留 Fortran）（`compile_commands.py:157-158`）。
6. 命令来源：`arguments`（列表）优先；否则 `command` 经 `shlex.split`
   （`compile_commands.py:160-167`）。二者都无 → 跳过（`compile_commands.py:163-164`）。
7. 逐 token 累积 `FileCompileFlags`（`compile_commands.py:169-204`）。

> **`${TREE}` 的实测代价**（`compile_commands.py:126-142` docstring 云云）：
> 一个从未见过占位符的读取器会把 `file=${TREE}/...` 相对 `directory=${TREE}/.` 解析成
> `<capture>/build_lapack/${TREE}/${TREE}/...`。**代码证据**：`_tree_expand` 在
> `tree_root is None` 时抛异常（`compile_commands.py:86-92`），所以现状是**拒绝**而非
> 静默解析——注释里的「产出了一个看似合理的路径」描述的是**旧行为**。

### 3.8 `compile_command_map(path)`（`compile_commands.py:212-214`）

返回 `{绝对源路径: FileCompileFlags}`。注意它调用 `parse_compile_commands(path)`
时**不传 `tree_root`**（`compile_commands.py:214`），因此对含 `${TREE}` 的文件会抛
`ValueError`。

---

## 4. `flat_cmake.py` — 协议 → 一个可重放的扁平构建

**产出物**：一个 `CMakeLists.txt`（默认名，`flat_cmake.py:77`）+ 若干 response 文件
（`.rsp`）。**不输出**：目标清单（target list）作为独立数据结构——目标清单是在渲染
时从 `Protocol` 现算的（`select()`，`flat_cmake.py:57-64`）。

**核心设计**（`flat_cmake.py:9-21` 注释云云）：不逐条复刻命令为 `add_custom_command`，
而是表达**意图**（这些源、这些 flag、这个产物），让 CMake 自己装配命令，以换取
CMake 正确的 `.mod` 顺序与输出命名。但**链接命令**是逐字重放的（见 4.6）。

### 4.1 公开入口

| 符号 | 位置 | 作用 |
|---|---|---|
| `Selection` | `flat_cmake.py:44-54` | `entries: list[CompileEntry]` + `missing: list[str]`。**是 list 不是 map**：一个 stem 可能是两个 unit（Fortran module + 其绑定的 C）。 |
| `select(protocol)` | `flat_cmake.py:57-64` | 直接 `list(protocol.compilation)`，不筛选。 |
| `object_name_for(stem, language)` | `flat_cmake.py:67-70` | **`del language` 后返回 `f'{stem}.o'`**——忽略语言。 |
| `flat_cmake(protocol, *, tree, extra_includes=(), cxx_driver='', name='CMakeLists.txt')` | `flat_cmake.py:74-125` | 渲染并写盘，返回 `CMakeLists.txt` 路径；并写 response 文件。 |

> **`object_name_for` 与主仓 `flip.py` 不同**。主仓 `scripts_v2/edd/flip.py:71-78` 有同名
> 函数，返回 `stem + '.cpp.o'` 或 `stem + '.f.o'`（**区分语言**，注释称两种形式不能共用
> 一个名字）。`alcorpora` 版**忽略语言**返回 `stem.o`。二者是不同实现，**包内 0 处调用
> `alcorpora` 版**（全仓 grep 无调用者）。

### 4.2 `flat_cmake()` 主流程（`flat_cmake.py:100-125`）

1. `str(tree)` → `_render(...)`（`flat_cmake.py:101-103`）。
2. 写 `<tree>/<name>`，父目录 `mkdir(parents=True, exist_ok=True)`
   （`flat_cmake.py:104-106`）。
3. **写 response 文件**（`flat_cmake.py:107-124`）：按 `protocol.products` 遍历，
   对 `prod.rspfiles` 每个路径：
   - `_expand(rsp, tree)`；非绝对则**相对命令运行目录 `cwd`**（`flat_cmake.py:116-120`）。
   - 内容 = 该 product 的 `stems` 对应**全部 unit 的输出**，一行一个，末尾补 `\n`
     （`flat_cmake.py:122-124`）。

### 4.3 `_render()` 头部与全局设置（`flat_cmake.py:128-182`）

| 步骤 | 位置 | 产物 |
|---|---|---|
| 文件头 | `flat_cmake.py:37-41`, `130` | `cmake_minimum_required(VERSION 3.16)` + 「勿手改」注释 |
| `has_fortran` | `flat_cmake.py:131`, `494-496` | 有 unit 的语言（缺省 `'fortran'`）为 `'fortran'` |
| `project(...)` | `flat_cmake.py:137-140` | 有 Fortran → `project(replay LANGUAGES C CXX Fortran)`，否则 `C CXX` |
| **不加** PIC | `flat_cmake.py:141-147`（注释） | 无任何 `CMAKE_POSITION_INDEPENDENT_CODE` 语句 |
| `link_driver` | `flat_cmake.py:135-136` | 任一 unit `language=='cpp'` 时取 `cxx_driver`，否则 `''` |
| 模块目录 | `flat_cmake.py:163-164` | `set(CMAKE_Fortran_MODULE_DIRECTORY "<tree>/bin/mod")`，**必须在第一个 target 之前** |
| 预处理开关 | `flat_cmake.py:165-181` | 若 `_build_preprocesses` 为假 → `set(CMAKE_Fortran_PREPROCESS OFF)` |

- `_build_preprocesses(selection)`（`flat_cmake.py:481-491`）：`any(e.preprocess for e in ...)`，
  **问 unit 自己的记录**，而不是问某个 flag。
- 模块目录与 `OFF` 都**必须在第一个 target 之前**（`flat_cmake.py:156-162`、`178-181` 注释云云）；
  代码事实是它们被 append 到 `lines` 的**早期**（`flat_cmake.py:163-181`），而第一个
  `add_custom_command` 在 `flat_cmake.py:194` 之后。

### 4.4 生成的源（`generated_inputs`）（`flat_cmake.py:184-209`）

`_generated_rules(protocol, tree)`（`flat_cmake.py:557-571`）：

- 对 `protocol.generated_inputs` 每项，`out = _expand(g['output'], tree)`。
- **按 output 去重**（`flat_cmake.py:567-568`）：同一个生成文件声明两次会「竞态或拒绝」。
- `depends = [_expand(d, tree) for d in g['depends']]`。
- 返回**按 output 排序**的 `(out, command, depends)` 列表（`flat_cmake.py:571`）。

渲染（`flat_cmake.py:192-209`）：每个规则输出
`add_custom_command(OUTPUT ...)` + `COMMAND ${CMAKE_COMMAND} -E make_directory <父目录>`
+ 命令 + 每条 `DEPENDS` + `VERBATIM`。

### 4.5 unit 的渲染（`flat_cmake.py:211-268`）

1. 建 `provider`：`module(小写) → e.stem`（`flat_cmake.py:224-227`）。
2. 建 `by_stem`（`flat_cmake.py:228-230`）。
3. **按 `(stem, language)` 排序**遍历（`flat_cmake.py:231`）——确定性来源。
4. `cwd = _expand(e.directory, tree)`，`out = _unit_output(e, tree)`（`flat_cmake.py:233-234`）。
5. 依赖：源文件 + 每个 `uses` 的提供者的输出（`flat_cmake.py:235-239`）。
6. **两步编译**：若 `e.preprocess` 非空，先出一条 `add_custom_command` 产出中间文件
   （`pp = _output_operand(e.preprocess, cwd, tree) or out`），再把 `pp` 加入依赖
   （`flat_cmake.py:247-258`）。`_output_operand`（`flat_cmake.py:503-520`）解析
   命令里的 `-o` 操作数。
7. 主 `add_custom_command(OUTPUT <out>)`：`WORKING_DIRECTORY <cwd>` + `make_directory`
   + `_command_line(_expand(e.command_line(), tree))` + 去重后的 `DEPENDS` + `VERBATIM`
   （`flat_cmake.py:259-267`）。

**`_unit_output(e, tree)`**（`flat_cmake.py:523-535`）：`e.output` 相对 `e.directory`
（cc 约定），**不是自己发明的路径**。

### 4.6 product 的渲染（`flat_cmake.py:270-323`）

1. `by_output = {_expand(p.output, tree): p}`（`flat_cmake.py:275`）。
2. 每个 product：收集成员 unit 的 object（`unit_objs`）与语言（`member_langs`）
   （`flat_cmake.py:279-288`）；缺省语言按 `'fortran'`。
3. 依赖 = 成员 object + 其 `libs` 中**本协议也产出**的那些（`flat_cmake.py:289-293`）。
4. 若 `prod.command` 存在：先为每个 `rspfiles` 出 `make_directory` 命令
   （`flat_cmake.py:306-311`），再出链接命令 `_product_command(...)`
   （`flat_cmake.py:312-315`）。
5. 末尾若有 products：`add_custom_target(_replay ALL DEPENDS <所有 output>)`
   （`flat_cmake.py:320-323`）。

**`_product_command(prod, cwd, unit_objs, tree, *, member_langs, link_driver)`**
（`flat_cmake.py:706-753`）：

- `text = _expand(prod.command, tree)`。
- **`@{objects}` 替换**（`flat_cmake.py:733-743`）：把占位符替换为本次选中 unit 的
  object，**相对 `cwd`** 拼写（`_OBJECTS_PLACEHOLDER = '@{objects}'`，`flat_cmake.py:703`）。
- 若 `link_driver` 为空，或 `'cpp' not in member_langs` → **原样返回**
  （`flat_cmake.py:749-750`）。
- 若 `prod.kind != 'exe'` 且非 `prod.shared` → 原样返回（静态归档不重链）
  （`flat_cmake.py:751-752`）。
- 否则 `_relink_with_cxx_driver`（`flat_cmake.py:756-787`）：用 `_command_argv` 切词，
  替换 `toks[0]` 为 `link_driver`，并**无条件追加**该 Fortran family 的 runtime
  （`runtime_libs`，来自 `data/compiler_flags.json`）。
- `_fortran_family_of(driver)`（`flat_cmake.py:790-811`）：按**连字符分量**匹配
  （能认 `x86_64-linux-gnu-gfortran-13`），无匹配返回 `None`（不重链）。

### 4.7 调用方声明与 corpus 自身注册（`flat_cmake.py:326-471`）

- **`extra_includes`**（`flat_cmake.py:326-330`）：逐个 `include_directories("...")`，
  默认空。
- **`support_files`**（`flat_cmake.py:349-396`）：来自
  `getattr(protocol, 'support_files', ())`（注意用 `getattr` 容错，`flat_cmake.py:349`）。
  每个 `{path, content}`：
  - 落盘位置规则（`flat_cmake.py:358-368`）：**裸名**（无 `/`）→
    `${CMAKE_CURRENT_BINARY_DIR}/<rel>`；**带目录** → `<tree_root>/<rel>`。
  - 内容用 **CMake bracket argument** `[[...]]`，`=` 数量动态增长直到 `]{eq}]` 不在
    内容中出现（`flat_cmake.py:375-376`）。
  - `file(MAKE_DIRECTORY ...)` 先建父目录（`flat_cmake.py:382-393`）。
  - 写 `file(WRITE "<out_path>" [[<content>]])`（`flat_cmake.py:395-396`）。
- **`tests`**（`flat_cmake.py:398-471`）：来自 `protocol.tests`。
  - `enable_testing()`（`flat_cmake.py:402`）。
  - `_test_path(text)` = `expand_tree(_cmake_string(text), tree)`（`flat_cmake.py:412-416`）。
  - `out_dirs`：扫描每个 test 命令里 `-DOUTPUT<...>=<value>` 的父目录
    （`flat_cmake.py:433-438`）。
  - `wd_dirs` = 各 test 的 `working_directory` ∪ `out_dirs`，凡在 tree 下的都
    `file(MAKE_DIRECTORY ...)`（`flat_cmake.py:439-444`）。
  - 逐 test 出 `add_test(NAME "..." COMMAND ...)`；**同名只注册第一个**
    （`flat_cmake.py:451-457`）。
  - 有 `working_directory`/`depends` 则 `set_tests_properties(... PROPERTIES ...)`
    （`flat_cmake.py:460-471`）。`depends` 用 `;` 连接（`flat_cmake.py:467`）。

### 4.8 命令如何交付（`flat_cmake.py:574-650`）

**这是「命令太长」问题的根机制**：

- `_SHELL_OPERATORS`（`flat_cmake.py:602-603`）：`&& || ; | & > >> < 2> 2>> << <<<`。
- `_command_argv(command)`（`flat_cmake.py:606-637`）：
  1. `shlex.split`；失败 → `None`。
  2. 剥掉**首尾**的 `:`/`&&`/`||`（shell 的 no-op 包裹，`flat_cmake.py:629-632`）。
  3. 若任一 token 是 shell 操作符 → `None`（必须过 shell）。
  4. 否则返回 argv 列表。
- `_command_line(command)`（`flat_cmake.py:640-650`）：
  - `None` → `COMMAND sh -c "<escaping>"`（`_shell_arg`，`flat_cmake.py:574-582`：只转义
    `\` 与 `"`）。
  - 否则 → `COMMAND "arg1" "arg2" ...`，**不打包成一个参数**。

**为什么**（`flat_cmake.py:587-601` 注释云云，附实测数字）：Linux 单个 execve 参数上限
`MAX_ARG_STRLEN`=131072；一条 126,616 字节的链接命令距墙 4KB。分成 argv 交付则只受
总量（约 2MB）限制。

### 4.9 preprocess 步骤重放（`flat_cmake.py:653-693`）

- `_CMAKE_FORTRAN_BOOKKEEPING = 'cmake_ninja_depends'`（`flat_cmake.py:658`）。
- `_replay_step(command, tree)`（`flat_cmake.py:661-693`）：若命令里出现该标记，按
  `&&` 切分，**丢弃含该标记的段**，其余段逐字保留后用 `&&` 重连；**全丢光则返回 `':'`**
  （shell no-op，`flat_cmake.py:693`）。
- 理由（注释云云）：该段读的是 CMake Fortran **target** 在 configure 期写的
  `FortranDependInfo.json`；扁平重放没有 target，所以该文件不存在，整段会失败。

### 4.10 `flags_from_command(command, source) -> list[str]`（`flat_cmake.py:891-981`）

**从 unit 自己的命令里回收 flag，去掉结构性部分**。分类依据来自
`_flags_of(driver)`（`flat_cmake.py:864-888`），它把 `data/compiler_flags.json` 的
`arity` 表按 driver family 展平成 7 个集合：`drop` / `keep_single` / `structural` /
`semantic` / `path` / `link_only` / `module_dir`。

逐 token 规则（`flat_cmake.py:922-981`）：

| 情况 | 动作 | 位置 |
|---|---|---|
| `tok in drop` | 丢掉 | `flat_cmake.py:929-931` |
| `tok in keep_single` 且不在 `takes_operand` | 保留（无操作数） | `flat_cmake.py:932-935` |
| `tok in structural` | 丢 flag **和**操作数（`i += 2`） | `flat_cmake.py:936-938` |
| `tok in semantic` | 保留 flag + 操作数 | `flat_cmake.py:939-942` |
| `tok in path` 且是 module_dir | 丢 flag + 操作数 | `flat_cmake.py:944-947` |
| `tok in path` | 保留 flag + 操作数 | `flat_cmake.py:948-950` |
| 粘连拼写（`-Dfoo` 等） | module_dir 前缀 → 丢；否则保留 | `flat_cmake.py:951-959` |
| 是源本身（三种拼写：绝对、basename、`<stem>-pp.*` 中间文件） | 丢掉 | `flat_cmake.py:960-978` |
| 其他 | 保留 | `flat_cmake.py:979` |

`_driver_family(driver)`（`flat_cmake.py:853-861`）：basename **前缀**匹配
`drivers` 表，**无匹配时回退 `'gfortran'`**。

> **`flags_from_command` / `object_name_for` / `_cmake_list` / `_ident` / `_resolve` 在包内
> 均无调用者**（grep 证实）。其中 `_cmake_list`（`flat_cmake.py:816-829`）、
> `_ident`（`flat_cmake.py:499-500`）、`_resolve`（`flat_cmake.py:475-478`）是**私有死码**；
> `flags_from_command` 与 `object_name_for` 是**公开但包内零调用**的 API
> （`flags_from_command` 仅被主仓测试 `tests/unit/...` 使用）。

### 4.11 `_expand` 之外的 CMake 逃逸（`flat_cmake.py:538-554`）

- `_expand(text, tree)`（`flat_cmake.py:538-550`）：`expand_tree` 后**若结果仍含 `${`** →
  抛 `ProtocolError`（`flat_cmake.py:546-549`）。因为 CMake 自己用 `${...}` 语法，
  残留占位符会被当成**空变量**，每个路径静默丢根。
- `_cmake_string(text)`（`flat_cmake.py:553-554`）：仅把 `\` 换成 `/`。

---

## 5. `seams.py` — 需要判断的四件事，作为类型化契约

**seam（接缝）的定义**：流程（`admit.py`）是一张表单；几乎每个字段都能从工程里读出，
只有**四个**不能（`seams.py:5-13` 注释云云）：

1. 当工程自己的构建系统不是默认时，怎么 build / verify；
2. 它构建前需要的 patch；
3. 它的程序运行需要什么（home 目录、资源树）；
4. 两次运行**合法地**如何比较（易变行、数值容差）。

**第五种响应**用于「表单本身不够用」：`protocol_gap`。

### 5.1 响应种类 `KINDS`（`seams.py:45-46`）

```python
KINDS = ('native_commands', 'prepare_ops', 'facts', 'declaration', 'protocol_gap')
```

一个不在其中的 `kind` → **拒绝**（`seams.py:174-176`），不猜测。

### 5.2 键白名单常量

**`FACTS_KEYS`**（`seams.py:61`）：`('artifact', 'field_model', 'chains', 'preparation', '_comment')`。
注释称这些是 `capture_verification` 真正读的键（`seams.py:50-51`）。

**`PREPARATION_KEYS`**（`seams.py:67-69`）：
`('home_env', 'resource_dir', 'scratch_subdir', 'config_env', 'config_glob', 'substitutions', 'alias_upper', 'env')`。

### 5.3 `Response`（`seams.py:76-91`）

| 字段 | 类型 | 含义 |
|---|---|---|
| `kind` | `str` | 上述 5 种之一 |
| `payload` | `dict` | 完整 JSON 对象（含 `kind` 自身） |
| `raw` | `str` | 原始文本（校验失败时要给人看） |
| `problems` | `list[str]` | 校验问题，默认空 |
| `ok`（property） | `bool` | `not self.problems`（`seams.py:89-91`） |

### 5.4 `SeamError`（`seams.py:72-73`）

「seam 的答案不可用」，**从不是对工程的判决**。

### 5.5 `parse(text) -> Response`（`seams.py:139-177`）— 只看结构

1. `json.loads(text)`；失败 → `_first_object(text)`（`seams.py:149-159`）。
2. `_first_object`（`seams.py:94-136`）：先剥 ```` ``` ```` 围栏与可选语言标签
   （`seams.py:110-117`）；整体不是 JSON 时，从每个 `{` 位置 `raw_decode` 找**最外层
   对象**（`seams.py:124-136`）。找不到 → `SeamError`。
3. 若是 `{"result": ..., "is_error": ...}` 信封且无 `kind`（`seams.py:161-166`）：
   `is_error` 为真 → `SeamError`；否则取 `obj['result']`，若为字符串再 `_first_object`。
4. 非 dict → `SeamError`（`seams.py:167-168`）。
5. 无 `kind` → `SeamError`（`seams.py:170-173`）；`kind` 不在 `KINDS` → `SeamError`
   （`seams.py:174-176`）。

**只决定读哪段文本，不决定是否可接受**——`kind` 与 schema 仍被强制（`seams.py:104-107`）。

### 5.6 `problems(resp) -> list[str]`（`seams.py:180-270`）— 逐 kind 的 schema

| kind | 规则 | 位置 |
|---|---|---|
| `native_commands` | `configure`/`build`/`test` 若存在，须为 str 或 `list[str]`；`build` 不得为空；`tree_subdir` 若存在须为 str | `seams.py:190-206` |
| `prepare_ops` | `ops` 须为非空 list；每个 op 须有 `run`（否则「什么都没有改变」）**和** `check`（否则不幂等、不可确认） | `seams.py:207-227` |
| `facts` | `value` 须为 dict；且**至少一个键在 `FACTS_KEYS`**（否则「惰性声明不是声明」）；`preparation` 若存在须为 dict，且键不得超出 `PREPARATION_KEYS` | `seams.py:229-253` |
| `declaration` | `value` 须为 dict；且**必须有 `comparison`** 键 | `seams.py:255-264` |
| `protocol_gap` | 必须有 `missing` | `seams.py:266-268` |

**为什么校验而非信任**（`seams.py:52-60`、`236-239` 注释云云，附实测）：一个用了
顶层 `env`/`home` 而非 `preparation.home_env` 的 `facts` 通过了所有其他检查，然后
**什么都没做**——捕获读到 `preparation` 为空，`staging: []`，参考运行没有环境、
退出 0、什么都没写。**代码证据**：`problems` 对 `facts` 确实检查了 `FACTS_KEYS`
与 `PREPARATION_KEYS`（`seams.py:234-253`）。

---

## 6. `volatiles.py` — 哪些行是「易变」的

**方法论**（`volatiles.py:1-14` 注释云云，代码可证）：`between()` 对两次运行做行差，
**按测量而非判断**得出易变行。它是**下界**：两次运行只能发现「这两次恰好变了」的行。

### 6.1 数字遮蔽与 shape（`volatiles.py:29-62`）

`_MASKS`（`volatiles.py:41-45`）**三条正则，顺序敏感**：

| 顺序 | 正则 | 替换为 |
|---|---|---|
| 1 | `\s*\d+\.\d*[eEdD][-+]?\d+` | `#` |
| 2 | `\s*\d+\.\d+` | `#` |
| 3 | `\s*\d+` | `#` |

每条都**吞掉数字前的空白串**（`\s*`）——这是让「一个机制 = 一个 shape」成立的关键
（`volatiles.py:35-40`）：打印字段会按数字宽度补齐，遮蔽数字本身会留下补齐，使
`at #:#:#` 与 `at #:#: #` 变成两种 shape。

`shape_of(line)`（`volatiles.py:48-62`）：`rstrip('\n')` → 依次 `_MASKS` → `' '.join(out.split())`
（**遮蔽后再折叠空白**）。

### 6.2 `Volatile`（`volatiles.py:65-74`）

| 字段 | 类型 | 含义 |
|---|---|---|
| `shape` | `str` | 移除了数字的行 shape |
| `cases` | `int` | 出现该 shape 的 deck 数 |
| `examples` | `tuple[str, ...]` | 两边的样子 |
| `render()` | `str` | `  {cases:>4} cases: {shape!r}   e.g. {ex}` |

### 6.3 shape ↔ 正则

- `_SHAPE_NUMBER_RE = r'[\d.]+(?:[eEdD][-+]?\d+)?'`（`volatiles.py:80`）。
- `_SHAPE_NUMBER_SEP = r'\s*' + _SHAPE_NUMBER_RE + r'\s*'`（`volatiles.py:88`）——数字**带走
  两侧空白**，因为 shape 自己不含空白。
- `_literal_as_regex(piece)`（`volatiles.py:91-104`）：`re.escape` → 还原被转义的空格 →
  每个空格串变 `\s+`。
- `drop_pattern(shape)`（`volatiles.py:107-118`）：按 `#` 拆分，用 `_SHAPE_NUMBER_SEP`
  连接各段的 `_literal_as_regex`，**首尾锚定** `^\s*...\s*$`。

### 6.4 时钟移位（`volatiles.py:137-179`）

- `clock_shifted(env=None)`（`volatiles.py:137-165`）：复制环境，设 `TZ`。
- `SHIFTED_TZ = 'XXX-14'`、`REAL_TZ = 'XXX+12'`（`volatiles.py:173-174`）。
- `shifted_stamp()`（`volatiles.py:177-179`）返回 `SHIFTED_TZ`。
- 用 POSIX 字面量而非 `Continent/City` 名：名字要经系统时区库，字面量由 libc 直接解析
  （`volatiles.py:168-172` 注释云云，代码即字面量）。
- **局限**（注释云云，代码未证实）：POSIX `TZ` 偏移被 libc 钳到 24 小时，只挪「一天」
  不挪「一年」，所以只打印年份的行仍不可见。

### 6.5 采集两次（`volatiles.py:399-440`）

`capture_twice(plan, env, work_root, *, shift_date=False)`：

1. 循环 `(False, shift_date)` 两次（`volatiles.py:417`）。
2. 每次 `dest = work_root / f'ref_{i}'`，存在则 `rmtree`（`volatiles.py:418-420`）。
3. `dataclasses.replace(env, origin=dest)`（`volatiles.py:421`）。
4. 第二次：`os.environ.update(clock_shifted())`，`finally` 里**恢复**（`volatiles.py:422-434`）。
5. `suite_mod.ensure_reference(plan, sub)`（`volatiles.py:428`）。
6. 捕获数为 0 → `RuntimeError`（`volatiles.py:436-438`）。
7. 返回 `(root_a, root_b)`。

### 6.6 差异与覆盖

| 函数 | 位置 | 作用 |
|---|---|---|
| `_golden_files(root)` | `volatiles.py:121-134` | `{相对路径: Path}`，两次运行写同一树，key 即配对依据 |
| `between(root_a, root_b, *, limit=60)` | `volatiles.py:182-216` | 逐文件逐行 `zip`（**按较短一侧**）；两边 shape 不同则合成 `'<a> != <b>'`；按 `(-cases, shape)` 排序 |
| `report(root_a, root_b, *, same_day=True)` | `volatiles.py:219-253` | 生成给人/agent 的证据文本；空则明说；`same_day` 加 CAVEAT |
| `declared_modes(plan)` | `volatiles.py:258-276` | 收集 plan 各 assertion 的 `drop`/`keep`/`mask` |
| `is_covered(a_line, b_line, modes, *, rtol, atol)` | `volatiles.py:279-316` | **跑 plan 的规则**判定两行是否已被覆盖 |
| `declared_slack(plan)` | `volatiles.py:319-334` | 从 `text_lockstep`/`field_assertion` 取 `rtol`/`atol`，缺省用 `compare.DEFAULT_RTOL/DEFAULT_ATOL` |
| `uncovered(root_a, root_b, modes, *, slack, limit=40)` | `volatiles.py:337-394` | **先 normalize 再逐位比较**，与 `lockstep` 一致 |
| `main(argv)` | `volatiles.py:443-508` | CLI：`--tree/--exe/--shift-date/--keep`，只报证据不决定规则 |

`is_covered` 与 `uncovered` 都**惰性 import** `alcorpora.verify.compare`（`volatiles.py:304`、
`354`），用 `compare.normalize` / `compare.numclose`。

> `uncovered` 的 `first-run` 版本按**原始行**问「这对覆盖了吗」，在一个「比较 0 差异」
> 的语料上报了 27 个未覆盖 shape（`volatiles.py:347-352` 注释云云）——因为 drop 一行会
> 改变行数，逐位比较随后全错位。现状代码先 `normalize` 两边再比（`volatiles.py:373-382`）。

---

## 7. `verification_plan.py` — 验收计划的 schema 与语义

**`verification_plan.json` 回答「怎么知道一次运行是正确的？」**，与协议
（回答「怎么构建」）是姊妹文件。它由 onboarding skill 生成，被 `verify/suite.py` 执行。

### 7.1 常量

| 常量 | 值 | 位置 |
|---|---|---|
| `PLAN_VERSION` | `1` | `verification_plan.py:52` |
| `BINDINGS` | `('target','tree','origin','results','work','jobs','input.name','input.stem','case_id','scratch')` | `verification_plan.py:58-59` |
| `GOLDEN_SOURCES` | `('reference_run', 'none')` | `verification_plan.py:64` |
| `VERDICT_KINDS` | `('diff', 'crash', 'timeout', 'slow')` | `verification_plan.py:68` |

### 7.2 顶层 schema（`VerificationPlan`，`verification_plan.py:240-274`）

| 字段 | 类型 | 必需 | 含义 |
|---|---|---|---|
| `plan_version` | `int` | ✅（须 `==1`） | 版本，见 `from_json` 拒绝逻辑 `verification_plan.py:307-313` |
| `target` | `Target` | ✅ | 被测对象（`_require`，`verification_plan.py:316`） |
| `protocol` | `str` | ❌ | 所属构建协议名（相对 plan 或 binding） |
| `cases` | `dict` | ✅ | 用例来源（`_require`，`verification_plan.py:318`） |
| `inputs` | `dict` | ❌ | 运行前放入 work 目录的东西 |
| `staging` | `tuple[dict,...]` | ❌ | 运行准备操作 |
| `run` | `Run` | ✅ | 如何执行（`verification_plan.py:321`） |
| `produced` | `tuple[dict,...]` | ❌ | 运行写出的产物 |
| `golden` | `Golden` | ✅ | 比对基准的来源（`verification_plan.py:323`） |
| `assertions` | `tuple[dict,...]` | ❌ | 判据 |
| `chains` | `dict` | ❌ | 重启链 |
| `report` | `dict` | ❌ | 报告选项 |
| `summary` | `dict` | ✅ | 计划的裁决（`verification_plan.py:327`） |
| `provenance` | `str` | ❌ | golden 证明了什么 |
| `comment` | `str` | ❌ | 说明 |

- `to_json()`（`verification_plan.py:278-301`）**经 `json.loads(json.dumps(...))` 归一化**
  再返回，使 tuple/list 差异不会让「读回来再写」看起来像变了。
- `save()`（`verification_plan.py:334-336`）：`indent=2`。
- `load()`（`verification_plan.py:338-361`）：文件不在则试 `<path>.gz`，解压后**顺手写出**
  展开版（`verification_plan.py:352-357`）；后缀为 `.gz` 直接解压。

### 7.3 `Target`（`verification_plan.py:86-122`）

| 字段 | 类型 | 约束 |
|---|---|---|
| `kind` | `str` | 须为 `'product'` 或 `'tree'` |
| `product` | `str` | `kind=='product'` 时**不得为空**（`verification_plan.py:407-411`） |
| `dirs` | `tuple[str,...]` | 候选目录，**必须是 binding**（`verification_plan.py:412-415`） |

**为什么 `dirs` 是列表**（`verification_plan.py:100-108` 注释云云）：同一 plan 要同时跑
「工程自己的构建」（产物在构建系统放的地方）与「协议驱动的扁平重放」（产物在
`<tree>/bin`）；机制**按名解析**，命中多个**拒绝**。

### 7.4 `Run`（`verification_plan.py:125-170`）

| 字段 | 类型 | 约束 |
|---|---|---|
| `kind` | `str` | `'process'` 或 `'suite'`（`verification_plan.py:417-419`） |
| `argv` | `tuple[str,...]` | `process` 时不得为空（`verification_plan.py:420-423`） |
| `cwd` | `str` | — |
| `jobs` | `int` | `suite` 且 argv 绑 `{jobs}` 时须 `>=1`（`verification_plan.py:512-518`） |
| `exit_accept` | `tuple[int,...]` | `process` 时不得为空（`verification_plan.py:424-428`） |
| `case_timeout_s` | `int` | **不得为 0**（`verification_plan.py:429-431`） |

### 7.5 `Golden`（`verification_plan.py:173-203`）

| 字段 | 类型 | 约束 |
|---|---|---|
| `source` | `str` | 须在 `GOLDEN_SOURCES` 内（`verification_plan.py:450-453`） |
| `root` | `str` | `reference_run` 时须为 binding 且**只能是 `{origin}`/`{results}`**（`verification_plan.py:463-469`、`594-628`） |
| `path` | `str` | golden 在 root 下的模板 |
| `stamp` | `str` | `source=='none'` 时**必需**（`verification_plan.py:454-461`） |

### 7.6 `cases` 的三种 shape

`cases.kind` 决定 discovery；执行器 `discover()`（`verify/suite.py:469-481`）分派到
`_discover_one_per_dir`、`_discover_case_list`、`_discover_registered`。

| kind | 结构 | 实测使用者 |
|---|---|---|
| `one_per_dir` | `root` + `exclude` + `id.from` + `input.name`/`id_spelling` + `skip_without_input` | `012-NASTRAN-95` |
| `case_list` | `root` + `files` + `include` + `record{sep,comment,deck,group_by,types}` + `deck_root` | `013-MYSTRAN` |
| `build_system_tests` | `tests: 'protocol.tests'` | `014-lapack` |

**实测的 discovery 规则（`verification/` 减 `Archive`）**：

`ALCorpora/benchmark/012-NASTRAN-95/verification_plan.json` 的 `cases` 为
`{"kind": "one_per_dir", "root": "${TREE}/verification", "exclude": ["Archive"]}`。
执行侧对应代码：

1. `root = _root(spec['root'], env)`（`verify/suite.py:463-466`、`473`）；
   `env.cases_root` 若给出则**覆盖** plan 的 root。
2. `_discover_one_per_dir`（`verify/suite.py:594-627`）：
   - `exclude = set(spec.get('exclude') or ())`（`verify/suite.py:603`）。
   - 逐 `sorted(root.iterdir())`；**`entry.name in exclude` 或以 `.` 开头 → 跳过**
     （`verify/suite.py:608-612`）。这就是「减 `Archive`」的实现。
   - 目录 → `case_id = entry.name`；用 `_find_input` 找输入（`verify/suite.py:613-618`）。
   - 文件 → `case_id = entry.stem`（若 `id.from=='stem'`）否则 `entry.name`，输入即该文件
     （`verify/suite.py:619-621`）。
   - **`skip_without_input` 为真才跳过无输入目录**；否则**计入**，让 `require_min` 把它
     显为缺口（`verify/suite.py:616-618`、`624-626`）。
3. `case_list` 模式：`_read` 递归处理 `INCLUDE` 链（`verify/suite.py:648-660`），
   列字段由 plan 的 `record` 映射。
4. `build_system_tests`：`_discover_registered`（`verify/suite.py:681-690`），用
   `env.protocol_tests`（来自 `Protocol.tests`）。

### 7.7 `inputs` / `staging` / `produced` / `assertions`

- **`inputs.from`**：`'input_only'` 或 `'case_dir'`（`process` run **必须**声明，
  `verification_plan.py:440-448`）。`case_dir` 表示把用例目录里除 `exclude_suffix` 外
  全部放入 work 目录。
- **`staging`**：每个 op 必须有 `op`（`verification_plan.py:480-483`）。op 词汇表
  （来自模板 `_staging._README`，说明性）：`env` / `mkdir` / `symlink` / `substitute` /
  `alias`。**代码侧**在 `verify/suite.py:apply_staging`（`:695`）及 `_alias`/`_substitute`/
  `_stage`（`:740`/`:766`/`:785`）实现。
- **`produced`**：每项须有 `name`（`verification_plan.py:471-478`）；`as` 是后续引用的别名。
- **`assertions`**：`kind` 必填（`verification_plan.py:485-489`）；**未知键被拒绝**
  （`_assertion_key_problems`，`verification_plan.py:227-238`）。各 kind 读取的键
  （`_ASSERTION_KEYS`，`verification_plan.py:214-224`）：

| kind | 读取的键 |
|---|---|
| `artifact` | `kind, path, exists, non_empty` |
| `text_lockstep` | `kind, produced, reference, drop, keep, mask, rtol, atol` |
| `field_assertion` | `kind, produced, reference, model, drop, keep, mask, rtol, atol` |
| `metric` | `kind, from, pattern, reduce, value, name, ratio` |
| `self_report` | `kind, in, reader, section_pattern, total_label, require_min, require_zero` |
| `suite` | `kind, in` |

### 7.8 `chains`（`verification_plan.py:521-572`）

| 字段 | 结构 | 约束 |
|---|---|---|
| `order` | `{case_id: [前置 case_id,...]}` | 值须为 list；不得自指；不得重复（`verification_plan.py:542-556`） |
| `carry` | `{as: <produced 的 as>}` | 有 `order` 则必须有 `carry`；`carry.as` 必须在 `produced` 的 `as` 集合里（`verification_plan.py:557-571`） |

### 7.9 `report` 与 `summary`

- `report.repeats`（模板云云）：重跑次数，**仅用于报告确定性，永远不是门禁**。
- `summary.require_min`：**必须非空**，且每个值须为 `int >= 1`（`verification_plan.py:382-395`）。
- `summary.require_zero`：每个名字须在 `VERDICT_KINDS` 内（`verification_plan.py:396-401`）。

**这是全文件最重要的一条检查**（`verification_plan.py:371-376` 注释云云）：一个不说
「必须发生了什么」的计划，可以被一次「结果从未被读到」的运行满足——两个语料的
summary 解析出 0 个通过用例，而 0 失败 / 0 崩溃 / 0 超时让它们读起来是干净的。

### 7.10 `problems()` 汇总（`verification_plan.py:365-495`）

检查清单（全部返回 list，不 raise）：

1. `_chain_problems`（`:379`）。
2. `_run_problems`（`:380`）——`suite` 绑 `{jobs}` 却未声明 `jobs`。
3. `summary.require_min` 缺失/空/含非正整数（`:382-395`）。
4. `summary.require_zero` 含非 `VERDICT_KINDS`（`:396-401`）。
5. `target.kind` 非 `product`/`tree`；`product` 为空；`dirs` 非 binding（`:403-415`）。
6. `run.kind`、`argv`、`exit_accept`、`case_timeout_s`（`:417-431`）。
7. `process` 的 `inputs.from`（`:440-448`）。
8. `golden.source`/`stamp`/`root`（`:450-469`）。
9. `produced[].name`（`:471-478`）。
10. `staging[].op`（`:480-483`）。
11. `assertions[].kind` + 未知键（`:485-490`）。
12. `_spelling_problems()`：所有含 `$` 的字符串过 `check_tree_invariant`
    （`:492-493`、`630-665`）。

**`_REGEX_KEYS = {'pattern', 'section_pattern'}`**（`verification_plan.py:645`）：这两类键
的值是**正则**，不适用 `$` 规则（`$` 在那里是行尾锚）。

### 7.11 plan 如何被主仓执行

执行器在 `alcorpora/verify/`（详见 §11.3）。主仓侧的入口链（证据来自主仓 import 扫描）：

- `scripts_v2/edd/generic_builder.py:46` import `alcorpora.flat_cmake.flat_cmake`；
  `:425-428` 调用它生成扁平构建。
- `scripts_v2/edd/build.py:12` import `alcorpora.verify.reference as bench`；
  用 `bench.run_benchmark_suite(...)` 跑 plan。
- `scripts_v2/edd/modules/edd_mods.py` / `bisect_mods.py` 调 `bench.ensure_origin`。
- `scripts_v2/util/f2c_diff.py:185` import `alcorpora.verify.compare` 的 `lockstep`/`normalize`。
- skill 侧 `.github/skills/edd-error-to-test/scripts/isolate_stem_check.py` 直接以子进程
  调 `python3 -m alcorpora.verify.cli <build> -x <exe> -b <baseline>`。

---

## 8. `private_protocol.py` — 构建协议（private protocol）

**定义**（`private_protocol.py:1-42` 注释云云，代码可证）：它**不是**一个 compile
database，而是一个**JSON 对象**，`compile_commands` 是它的**一个元素**。理由：转译器
只需要 cc，流程还需要三样 cc 装不下的东西（哪些 unit 提供/使用 module、链接产物、
需要先生成的源）。

### 8.1 常量

| 常量 | 值 | 位置 |
|---|---|---|
| `PROTOCOL_VERSION` | `1` | `private_protocol.py:64` |
| `_NODE_KEY` | `'protocol_version'` | `private_protocol.py:71`（旧数组形状的判别键） |
| `_CC_KEYS` | `('directory','file','command','arguments')` | `private_protocol.py:75` |
| `BUILD_SECTIONS` | `('flags','module_dirs','include_dirs')` | `private_protocol.py:317` |

### 8.2 `canonical_stem(stem) -> str`（`private_protocol.py:88-100`）

去掉**一个**尾部扩展名（`_ANY_SUFFIX = r'\.[A-Za-z][A-Za-z0-9]*$'`，`:83`）；**保留大小写**
（Fortran 大小写不敏感，但构建系统的 object 命名敏感，归一化会让两个不同的 unit 冲突）。

### 8.3 `CompileEntry`（`private_protocol.py:105-212`）

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `directory` | `str` | — | 命令运行的目录 |
| `command` | `str` | — | 标准格式的命令行；空表示「由 `arguments` 携带」 |
| `file` | `str` | — | 源文件 |
| `output` | `str` | `''` | 命令写的 object，**相对 `directory`** |
| `arguments` | `tuple[str,...]` | `()` | 命令的 argv 形式（保留空格，不 join） |
| `stem` | `str` | `''` | 扩展名无关身份，`__post_init__` 里 `canonical_stem` 归一（`:145-149`） |
| `provides` | `tuple[str,...]` | `()` | 本 unit **定义**的 Fortran module |
| `uses` | `tuple[str,...]` | `()` | 本 unit **使用**的 module |
| `language` | `str` | `''` | 自由标签（`'fortran'`/`'cpp'`…）；旧名 `variant` 仍读（`:200`） |
| `preprocess` | `str` | `''` | 预处理步骤命令（有则两段式编译） |

- `command_line()`（`:151-156`）：`command` 优先，否则 `shlex.join(arguments)`。
- `to_json()`（`:158-176`）：空字段不写。
- `from_json()`（`:178-202`）：`command` 与 `arguments` **至少一个有**，`directory`/`file`
  必须存在，否则 `ProtocolError`。
- `as_compile_command()`（`:204-212`）：投影成四字段 cc 对象。

### 8.4 `Product`（`private_protocol.py:217-310`）

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `output` | `str` | — | 产物路径 |
| `kind` | `str` | — | `'archive'` \| `'exe'` |
| `shared` | `bool` | `False` | `archive` 是 `.so` 还是静态 |
| `stems` | `tuple[str,...]` | `()` | 成员，**按 stem 不是文件名**；旧名 `members`/`objects` 仍读（`:302-304`） |
| `libs` | `tuple[str,...]` | `()` | 链接的库，**是路径**（可能是外部库） |
| `driver` | `str` | `''` | 驱动 |
| `flags` | `tuple[str,...]` | `()` | 链接 flag |
| `command` | `str` | `''` | **精确**的链接命令 |
| `directory` | `str` | `''` | `command` 运行的目录（空 = tree 根） |
| `rspfiles` | `tuple[str,...]` | `()` | 命令读的 response 文件（`@<path>`） |

- `from_json` 只强制 `output`/`kind`（`:292-295`）。
- `rspfiles` 只记录**文件**，内容由 `flat_cmake` 用 `stems` 现写（`:260-269`）。

### 8.5 `normalise_build(build)`（`private_protocol.py:320-349`）

把两种 `optimize` 拼写（`{'flags': {'optimize': {...}}}` 与顶层 `{'optimize': {...}}`）
归一到后者嵌套形式；空字段**省略**，因此 `{}` 表示「什么都没声明」。

### 8.6 `Protocol`（`private_protocol.py:354-642`）

| 字段 | 类型 | 默认 |
|---|---|---|
| `compilation` | `list[CompileEntry]` | `[]` |
| `products` | `list[Product]` | `[]` |
| `generated_inputs` | `list[dict]` | `[]` |
| `own_roots` | `tuple[str,...]` | `()` |
| `tests` | `list[dict]` | `[]` |
| `support_files` | `list[dict]` | `[]` |
| `capture` | `dict` | `{}` |
| `prepare` | `list[dict]` | `[]` |
| `build` | `dict` | `normalise_build(None)` |
| `version` | `int` | `1` |
| `comment` | `str` | `''` |

**序列化方法**：

| 方法 | 位置 | 说明 |
|---|---|---|
| `to_compile_commands()` | `:441-443` | 只看编译一半 |
| `from_compile_commands(entries, *, stems=None)` | `:445-460` | 弱形式：products 为空 |
| `to_cc()` | `:463-480` | **导出**为合法 cc 数组，剥掉 cc 未定义字段 |
| `to_json()` | `:482-508` | **每个 section 都写**（空的写 `[]`） |
| `from_json(d)` | `:510-536` | 接受 object 或**旧数组形状**；`compilation` 旧名也读（`:534-535`） |
| `_from_object(d)` | `:538-561` | 版本不符 → `ProtocolError` |
| `save(path)` | `:563-573` | 写**未压缩** JSON（`indent=1`） |
| `load(path)` | `:575-581` | 支持 gzip（magic `\x1f\x8b`） |
| `problems()` | `:583-642` | 见下 |

**`problems()` 检查清单**（`private_protocol.py:583-642`）：

1. 每个 entry 的 `directory`/`command`/`file`/`output` 过 `check_tree_invariant`
   （`:592-596`）。
2. **`(stem, language)` 唯一**：同 stem 同语言出现两次 → 报错；同 stem 不同语言合法
   （`:597-607`）。
3. `generated_inputs[].output`/`command` 非空（`:609-614`）。
4. 每个 product 的 `stems` 都能在 `compilation` 里找到（`:616-627`）。
5. `prepare[]` 每项须有 `check`（否则每次构建都跑）与 `run`（否则永远满足不了自己的
   check）（`:629-641`）。

### 8.7 与 public protocol 的关系

**本文件里没有出现 `public`/`private protocol` 这对词**。代码事实是：

- 磁盘上的是**对象**（含 `stem`/`language`/`output` 等 cc 未定义字段），**不是**一个
  合法 cc——所以 `to_cc()` 存在，负责导出。
- `to_cc()` 的 docstring 称，实测 clangd 18.1.3 的 cc 加载器是**严格白名单 + 全有或全无**，
  一个条目多一个 `stem` 就会**整份拒载**（`:469-478`）。**这是注释云云，代码未证实**
  （代码只是实现了这个投影）。
- 旧数组形状仍能读（`:510-536`），判别键是 `protocol_version`（`_NODE_KEY`）。

---

## 9. `agent.py` — 子模块侧的 agent 抽象

**定位**：在 seam 处问一个问题、拿到**类型化**答案、**校验**它。agent 本身不被赋予
特殊地位——它就是一个恰好是语言模型的库函数（`:1-24` 注释云云）。

### 9.1 两类失败，刻意分开

| 异常 | 位置 | 含义 | 是否重试 |
|---|---|---|---|
| `AgentUnavailable` | `agent.py:39-40` | **够不到 agent**（没有命令、崩溃、超时）。**从不是对工程的判决**。 | 否，流程以自身状态退出 |
| `SeamFailed` | `agent.py:43-52` | agent **答了**，但答案不可用（坏 JSON、缺 `kind`、payload 不全）。**带 `raw`**。 | 是，在 seam 自己的预算内 |

### 9.2 `Agent`（`agent.py:55-64`）

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `cmd` | `str` | `'claude'` | 可覆盖，测试无需 LLM |
| `timeout_s` | `int` | `900` | — |
| `log_dir` | `Path \| None` | `None` | 落盘目录 |
| `max_calls` | `int` | `6` | 预算 |
| `calls` | `int` | `0` | 已用 |
| `cache` | `dict` | `{}` | 键 `(seam, signature)` |

- `available()`（`:66-67`）：`bool(cmd and shlex.split(cmd))`。
- `ask(seam, prompt, cwd, *, signature='')`（`:69-125`）：

  1. 不可用 → `AgentUnavailable`（`:77-80`）。
  2. 命中缓存 → 直接返回（`:82-83`）——**同一失败第二次运行必须给出同一答案**，否则
     语料与自己不可比（`:20-24` 注释云云）。
  3. 预算用尽 → `AgentUnavailable`（`:84-87`）。
  4. `argv = shlex.split(cmd) + ['-p', '--output-format', 'json']`（`:89`）。
  5. `subprocess.run(argv, input=prompt, cwd=cwd, capture_output=True, text=True,
     timeout=..., env=None)`（`:95-98`）——**prompt 走 stdin，绝不进 argv**（`:92-94`
     注释云云：回退路径会把整棵树交给 agent，argv 有硬上限）。
  6. `FileNotFoundError` → `AgentUnavailable`；`TimeoutExpired` → `AgentUnavailable`
     （`:99-103`）。
  7. 先 `_save(...)` **落盘**再判定（`:112`）。
  8. 返回码非 0 → `AgentUnavailable`（`:113-116`）。
  9. `seams.parse(out)` 抛 `SeamError` → `SeamFailed(raw=out)`（`:117-120`）。
  10. `seams.problems(resp)` 非空 → `SeamFailed`（`:121-123`）。
  11. 否则写缓存并返回（`:124-125`）。

- **只看 stdout**（`agent.py:105-110` 注释云云）：`claude -p --output-format json` 的信封
  在 stdout，其他输出在 stderr；合并会破坏 `json.loads`。
- `_save(seam, signature, out, err, rc)`（`:130-140`）：`log_dir` 为 `None` 则直接返回；
  文件名 `f'{self.calls:02d}-{seam}-{digest}.json'`，`digest` 是
  `sha256(f'{seam}\0{signature}')[:16]`。**原始答案即使不可用也保留**。

**「agent 是库函数」的具体含义**：它可失败、可超时、可返回畸形——这三类都在
`ask()` 里被显式处理，且都不是对工程的判决。

---

## 10. `data/` 目录

`ALCorpora/alcorpora/data/` 只含**一个**文件：`compiler_flags.json`（7,127 字节）。
唯一读取点是 `flat_cmake._flag_table()`（`flat_cmake.py:844-850`），惰性加载、模块级
缓存（`_FLAG_TABLE`，`flat_cmake.py:841`）。

### 10.1 `compiler_flags.json` 结构

| 顶层键 | 内容 |
|---|---|
| `comment` | 说明：每个 driver 如何「拼写」其选项，作为**数据**而非 if-chain |
| `why_arity_matters` | 为什么 arity 是唯一必须正确的东西 |
| `arity` | 六个子表：`structural_pair` / `semantic_pair` / `path_pair` / `link_only` / `module_dir` / `drop` / `keep_single` |
| `drivers` | family → basename **前缀**列表 |
| `runtime_libs` | family → 该 Fortran driver 每次链接都带的 runtime 库 |

### 10.2 `arity` 子表（被 `_flags_of` 消费，`flat_cmake.py:864-888`）

| 子表 | `all`（通用） | `by_driver` |
|---|---|---|
| `structural_pair` | `-o` `-MT` `-MF` `-MQ` | 无 |
| `semantic_pair` | `-U` `-D` | 无 |
| `path_pair` | `-I` `-isystem` | gfortran: `-I -J -isystem`；ifort/ifx: `-I -module -isystem`；flang: `-I -J -isystem`；clang: `-I -isystem` |
| `link_only` | `-l -L -Wl, -shared -static` | 无 |
| `module_dir` | — | gfortran: `-J -fmoddir`；ifort/ifx: `-module -module:`；flang: `-J -module -fmoddir`；cxx: `[]` |
| `drop` | `-c -S -E -fpreprocessed -pipe -MMD`（共 7 项） | 无 |
| `keep_single` | 55 项 | 无 |

> **注意 `drop` 的语义边界**：`link_only` 与 `keep_single` 在 `_flags_of` 里被返回，
> 但在 `flags_from_command` 的循环中**从未被查询**——`link_only` 与 `keep_single`
> 之外，`keep_single` 只在 `flat_cmake.py:932-935` 用到。`drop` 里**含 `-c` 与 `-E`**，
> 这正是 `flags_from_command` 能剥掉「编译/预处理」结构 token 的来源。

### 10.3 `drivers` 与 `runtime_libs`

- `drivers`：`gfortran: [gfortran, mpif90, mpif77, f95, f90]`；
  `ifort: [ifort, ifx, mpiifort]`；`flang: [flang, flang-new]`；
  `cxx: [g++, c++, clang++, mpicxx, mpic++, cc]`（8 项）；`comment` 另计。
- `runtime_libs`：`gfortran → -lgfortran`；`ifort → -lifcore`；
  `flang → -lflang_rt.runtime`。**C++ family 缺失（不是空串）**——注释称「一个由 C++
  链接的语料本来就没有 Fortran runtime，给它加一个是加它从未有过的依赖」。

---

## 11. 消费侧：`onboard/`、`verify/` 与主仓如何执行 plan

### 11.1 `alcorpora/onboard/` — 抽取器

| 模块 | 职责 |
|---|---|
| `extract.py`（2892 行） | 主抽取器。模块 docstring：从**已有构建树**读协议，只用构建系统自己的子工具（`ninja -t targets all/query/commands/compdb`），**从不自己解析 manifest**。 |
| `make_extract.py`（613 行） | GNU make 驱动的构建的抽取路径：`make -Bn <target>`。 |
| `selfcheck.py`（283 行） | **证明**协议：从协议生成纯 Fortran 构建、编译、与工程自己的工具链产物比对。 |

关键 `extract.py` 符号（行号见 §0 扫描）：
`capture_build`(`:1148`)、`capture_prepare`(`:1190`)、`capture_tests`(`:1428`)、
`capture_support_files`(`:1506`)、`extract_protocol`(`:1569`)、
`extract_and_prove`(`:1776`)、`_prove`(`:1799`)、`infer_tree_root`(`:1829`)、
`capture_verification`(`:1909`)。`selfcheck.self_check(protocol, ...)` 在 `:184`，
内部调 `flat_cmake(protocol, tree=scratch)`（`onboard/selfcheck.py:235`）。

### 11.2 `alcorpora/verify/` — 执行器

| 模块 | 职责 |
|---|---|
| `suite.py`（1351 行） | **唯一机制**：plan 进，裁决出。替代三代三语料各 700~800 行的 Python 脚本。 |
| `reference.py`（453 行） | 参考实例：`run_benchmark_suite`、`ensure_origin`、`origin_ready`、`plan_env`、`load_plan`。 |
| `cli.py`（171 行） | `python3 -m alcorpora.verify.cli <build_dir>`。 |
| `compare.py`（351 行） | `normalize` / `lockstep` / `numclose` 与 `DEFAULT_RTOL`/`DEFAULT_ATOL`。 |
| `counts.py`（105 行） | `BenchCounts`：解析裁决输出里的计数行。 |
| `log.py`（243 行） | 带 `Action` 的颜色/计时日志（主仓大量 import 它）。 |

**执行主链**（`suite.py`）：

- `Env`（`:62-79`）：`target`/`tree`/`origin`/`results`/`jobs`/`cases_root`/`protocol_tests`/`home`。
  注释强调 `Env.tree`（被测树）**不等于** plan 的 `${TREE}`（捕获树）（`:63-70`）。
- `_bindings(env, case)`（`:134-174`）与 `resolve(text, env, case)`（`:177-189`）：
  `${TREE}` 先展开，再按 binding 名**从长到短**替换；**未知 binding 保留原样**不置空。
- `discover(plan, env)`（`:469-481`）：按 `cases.kind` 分派（见 §7.6）。
- `run(plan, env)`（`:975`）：`plan.problems()` 校验 → discover → 逐用例 `_run_process`
  （`:820`）或整套 `_run_suite`（`:1091`）→ `_check_assertions`（`:854`）→ `_finish`。
- `_finish`（`:1153-1184`）：算 `counts`；若有 `suite_stdout` 跑 `check_self_reports`
  （`:282`）并把投诉合成一个 `diff` 结果；`ok = _meets(plan, results, counts)`（`:1171`）。
- `_count`（`:1187-1200`）：`pass`/`diff`/`timeout|slow`/`crashed` 四类。
- `_meets`（`:1207-1226`）：先 `require_zero`，再 `require_min`。

> **一处代码事实，值得记录**：`CaseResult.verdict` 的取值是
> `pass | diff | timeout | crashed | slow`（`suite.py:97`），而 `_count` 把
> `crashed` 计入 `c.crash`（`:1197-1198`），`_meets` 的 `require_zero` 用 `'crash'`
> 查 `counts.crash`（`:1216-1217`）——即**声明里写 `crash`，实际 verdict 拼写是
> `crashed`**，两者由 `_count` 的映射对齐。另：`_meets` 把 `'slow'` **硬编码为 0**
> （`:1217`、`:1221`），所以 `require_zero: ['slow']` 永远不会被触发、
> `require_min: {'slow': N}` 永远无法满足。**待确认**：这是否是有意为之。

### 11.3 主仓如何执行 plan（已验证的接缝）

| 主仓位置 | 事实 |
|---|---|
| `src/compile_commands.py:17` | `from alcorpora.tree_anchor import TREE, expand_tree`（唯一直接依赖 L0 接缝） |
| `scripts_v2/__init__.py:11-13` | 把 `<repo>/ALCorpora` 插入 `sys.path`（主仓能 import 的前提） |
| `scripts_v2/edd/generic_builder.py:46` | `from alcorpora.flat_cmake import flat_cmake` |
| `scripts_v2/edd/generic_builder.py:425-428` | 调 `flat_cmake(selection.as_protocol(merged), tree=build_dir, extra_includes=[...], cxx_driver=...)` |
| `scripts_v2/edd/build.py:12` | `from alcorpora.verify import reference as bench` |
| `scripts_v2/build_plan.py:26` | `from alcorpora.private_protocol import TREE, Protocol` |
| `scripts_v2/compile_facts.py:49,480` | `PROTOCOL_VERSION`；`TREE, expand_tree` |
| `scripts_v2/protocol_variant.py:54` | `TREE, CompileEntry, Product, Protocol, ProtocolError` |
| `scripts_v2/util/f2c_diff.py:185` | `from alcorpora.verify.compare import lockstep, normalize` |
| `scripts_v2/test.py:31-33` 等 | `alcorpora.verify.log` 的 `log`/`Action`/`C` |

**`alcorpora.onboard` 与 `admit.py` 在主仓中零引用**：onboarding（产出
`protocol.json`/`verification_plan.json`）是 ALCorpora 侧、skill 期的离线活动；主仓
只在运行时**消费**已产出的两份数据。

### 11.4 与 `output_layout.py` 的关系

`output_layout.py` 是包内**输出目录的唯一规则**（`output_layout.py:1-40` 注释云云）：

- `RESULTS_DIR = 'benchmark_results'`（`:56`）、`RUN_OUTPUT_DIRS = (RESULTS_DIR, '.work')`
  （`:73`）——搜索结果必须跳过它们。
- `assign_dirs(sources, roots=None)`（`:76-106`）：源 → 相对**其所属树根**的目录；
  `''` 表示树根扁平。
- `final_dirs(...)`（`:109-126`）：同 `assign_dirs`，但树根处用**根自己的名字**而非 `''`。
- `_owning_root(source, roots)`（`:129-136`）：**最长**包含它的根。
- `roots_from_compile_commands(cc_path, *, tree_root=None)`（`:139-172`）：build tree =
  条目的 `directory` 集合；corpus tree = 不在 build tree 下那些文件的 `dirname` 的
  `commonpath`。
- `find_repo_root(start)`（`:175-189`）：向上找含 `.git` 或 `.github` 的目录；
  **问文件系统，不问 git**。
- `stem_key(source, dirs)`（`:192-204`）：`"<dir>/<name>.<ext>"`，一个拼写供所有消费者用。

---

## 附录 A：跨模块关键常量速查

| 名字 | 值 | 位置 |
|---|---|---|
| `TREE` | `'${TREE}'` | `tree_anchor.py:21` |
| `FORTRAN_EXTS` | 14 个后缀（大小写各一套） | `compile_commands.py:19-20` |
| `KINDS` | 5 种 seam 响应 | `seams.py:45-46` |
| `PROTOCOL_VERSION` | `1` | `private_protocol.py:64` |
| `PLAN_VERSION` | `1` | `verification_plan.py:52` |
| `_OBJECTS_PLACEHOLDER` | `'@{objects}'` | `flat_cmake.py:703` |
| `_CMAKE_FORTRAN_BOOKKEEPING` | `'cmake_ninja_depends'` | `flat_cmake.py:658` |
| `_SHELL_OPERATORS` | 13 个 shell 操作符 | `flat_cmake.py:602-603` |
| `SHIFTED_TZ` / `REAL_TZ` | `'XXX-14'` / `'XXX+12'` | `volatiles.py:173-174` |
| `RESULTS_DIR` | `'benchmark_results'` | `output_layout.py:56` |

## 附录 B：本文未能自证的结论（`待确认`）

| # | 结论 | 现状 |
|---|---|---|
| 1 | `src/compile_commands.py` 与本包 `alcorpora/compile_commands.py` 为何重复 | 代码未给判据 |
| 2 | `seams.py` / `compile_commands.py` 里若干「实测数字」注释 | 只有注释支撑，**代码未证实** |
| 3 | clangd 18.1.3 严格白名单拒载 | **注释云云，代码未证实** |
| 4 | `_meets` 把 `'slow'` 硬编码为 0 是否有意 | 代码事实明确，意图未标注 |
| 5 | `flat_cmake.object_name_for` 忽略 `language` 是否与主仓 `flip.py` 版有意分歧 | 代码事实明确，意图未标注 |
| 6 | `POSIX TZ` 被 libc 钳到 24 小时 | 注释云云，代码未证实 |
