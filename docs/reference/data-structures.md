# 参考 — 有意设计的数据结构（schema 总集）

> 本文件把两个仓库里**有意设计的持久化数据结构**（JSON / YAML / TSV）集中描述：
> 每个结构的**逐字段 schema**、谁生产、谁消费、以及字段语义的代码出处。
> 内嵌的 Python 运行时对象（dataclass / ctx 字段）不在此列——它们各自的
> 权威章节在 [`../kernel/`](../kernel/)（HIR、CppIR、PassContext、符号表…）。
>
> 本文件的样例值取自仓库里真实存在的文件；凡样例与 schema 描述不一致处，
> **以 schema 描述（代码）为准**，样例仅作形状参考。所有断言带 `文件:行号`。

数据流里的每一环都靠这些结构传递；把它们对齐，就对齐了整个系统：

```
ALCorpora 侧（PDD，语料是数据）          本仓侧（EDD/TDD，部署事实）
─────────────────────────────────         ─────────────────────────────
benchmark.csv         语料登记表
protocol.json         构建协议    ──┐
verification_plan.json 验证协议   ──┼──▶ f2c_<corpus>.json  消费方式（本仓）
declaration.json      比较声明     │    config.json         prompt + edd + agent
facts.json            运行事实     │    f2c_state.json      EDD 系统状态
prepare-ops.json      幂等准备     ┘    todo_v2.yml         TDD 待办
                                        benchmarks/history/…/META  归档快照
                                        progress_*.json     进度/依赖图
```

---

## 1. `config.json`（本仓根）— EDD/TDD 引擎的输入

三个顶层键：`prompt` / `edd` / `agent`。它是**部署事实**（随机器、随人），
不是协议数据；协议在 `ALCorpora/`，本文件只说"怎么消费"。

### 1.1 `prompt`

| 键 | 类型 | 语义 |
|---|---|---|
| `prompt.tdd` | `List[str]` | TDD 修复的 prompt 模板行，含 `{first_todo}` / `{entry_id}` 占位符；逐行拼接成给外部 agent 的 prompt |
| `prompt.error_to_test` | `List[str]` | 从失败 stem 提炼最小复现的 prompt 模板，占位符 `{stem}` / `{subdir}` / `{src_file}` / `{fail_summary}` / `{build_log}` |
| （其余） |  | 每个 EDD 层各有自己的模板键 |

模板占位符由 `scripts_v2/edd/agent.py` 填充（见 [`../engine/edd-orchestration.md`](../engine/edd-orchestration.md)）。
模板**逐行**存储（`List[str]`）而不是一个大字符串，是为了 diff 友好。

### 1.2 `edd`

| 键 | 类型 | 语义 |
|---|---|---|
| `edd.retry_reset_states` | `List[str]` | 遇到这些状态时把 stem 重置重试 |
| `edd.fix_trigger_states` | `List[str]` | 这些状态触发 `--fix` 流程（进 EDD→error-to-test） |
| `edd.max_fix_attempts` | `int` | 单个 stem 的最大修复尝试次数 |
| `edd.max_verify_retries` | `int` | 验证最大重试次数 |
| `edd.agent_timeout_min` | `int` | 外部 agent 调用超时（分钟） |

仓库实测值：`retry_reset_states` 与 `fix_trigger_states` 均为
`["BUILD_FAIL","CRASHED","DIFF","SLOW","TIMEOUT"]`（`fix_trigger` 少一个 `WIP`），
`max_fix_attempts:100`、`max_verify_retries:3`、`agent_timeout_min:120`。

### 1.3 `agent`

`agent` 是一个 `List[dict]`，每项 `{name, args}`；`args` 里的 `{prompt}` 被替换成实际 prompt。
`--agent <name>` 按 `name` 选中一项。仓库内置 5 项：`reasonix` / `opencode` / `copilot` /
`claude` / `codex`。

---

## 2. `f2c_<corpus>.json`（本仓根）— 一个语料的消费方式

仓库有 `f2c_nastran95.json` / `f2c_mystran.json` / `f2c_lapack.json`。
键固定，逐字段如下（以 `f2c_mystran.json` 为样例）：

| 键 | 类型 | 语义 |
|---|---|---|
| `tree_root` / `target_dir` | `str` | 构建树目录（如 `build_mystran`） |
| `protocol` | `str` | 指向 `ALCorpora/benchmark/<NNN>-<name>/protocol.json` |
| `binary_name` | `str` | 目标二进制名（如 `mystran`） |
| `driver_pair` | `str` | `"gfortran->g++"` 形式，索引 `scripts_v2/data/driver_map/pairs/` |
| `object_rule` | `str` | （可省）对象粒度，NASTRAN 为 `"stem"` |
| `cpp_root` | `str` | 生成的 C++ 落点，模板 `"${TREE}/cpp_candidates"` |
| `runtime_include` | `str` | 运行时头文件 include 根（`"src"`） |
| `policy_flags` | `List[str]` | 强制的策略 flag：`-falign-functions=64`、`-DF2C_NO_BLAS` |
| `include_dirs` | `List[str]` | 源工程 include 目录 |
| `fc` | `str` | Fortran 编译器 |
| `pipeline_args` | `List[str]` | 传给 `run_pipeline.py` 的参数（如 `--fc gfortran --fno-automatic`） |
| `origin_instance` | `str` | 参考构建实例名（`"origin_release"`） |
| `optimize` | `Dict[str,str]` | （仅 LAPACK）转换后 C++ 的 `-O` 级映射 |
| `comment` / `comments` | `str`/`Dict` | 说明；`comments.optimize` 记录了 LAPACK 的 -O2→-O3 缘由 |

**关键纪律**：这些 config **不重述构建**——构建在 protocol 里。config 只声明消费方式。

---

## 3. `ALCorpora/benchmark/<NNN>-<name>/protocol.json` — 构建协议

`protocol_version: 1`。顶层 11 键（NASTRAN 实测）：
`protocol_version` / `capture` / `compile_commands` / `generated_inputs` /
`products` / `build` / `prepare` / `own_roots` / `tests` / `support_files` / `comment`。

### 3.1 `compile_commands`

每个元素描述一个**源文件怎么被编译**：

| 字段 | 类型 | 语义 |
|---|---|---|
| `directory` | `str` | 编译时工作目录，含 `${TREE}` 模板（如 `"${TREE}/source/mds"`） |
| `file` | `str` | **绝对**源文件路径（捕获期拼写） |
| `command` | `str` | 完整命令行（捕获期拼写，含 flag 与 `-o`） |
| `output` | `str` | 目标 .o 路径（含 `${TREE}`） |
| `stem` | `str` | 稳定标识：源树相对路径去扩展名（如 `"source/mds/bldpk"`） |
| `language` | `str` | `"fortran"` / `"cpp"` |

`stem` 是全系统的主键——`f2c_state.json`、`todo_v2.yml`、EDD flips 都以它为键。

### 3.2 `products`

每个产物（静态库 / 可执行）：

| 字段 | 类型 | 语义 |
|---|---|---|
| `output` | `str` | 产物路径（含 `${TREE}`） |
| `kind` | `str` | `"archive"` / `"executable"` |
| `stems` | `List[str]` | 组成该产物的全部 stem |

### 3.3 `build`

构建（链接/归档）命令的容器对象。NASTRAN 实测为 `{}`（空）——即该语料的
构建完全由 `compile_commands` 的 `output` 与 `products` 推得。

### 3.4 `prepare`

**幂等**准备操作的列表（近期引入）。每项：

| 字段 | 类型 | 语义 |
|---|---|---|
| `op` | `str` | 操作名（唯一） |
| `check` | `str` | shell 命令，**退出 0 表示已完成**（幂等判据） |
| `run` | `str` | shell 命令，仅在 check 非 0 时执行 |

例（NASTRAN）：把 Makefile 的 `DELETE = del` 改成 `rm`、
把 `-fcray-pointer` 扩成含 `-fallow-argument-mismatch` 等。
`check` 先行保证了重复执行安全（"run at most once"）。

### 3.5 其余键

| 键 | 语义 |
|---|---|
| `capture` | 捕获元数据（NASTRAN 为 `{}`） |
| `generated_inputs` | 构建期生成、非源文件形式的输入（LAPACK 有 3489 项） |
| `own_roots` | 属于本语料自身的源码根（MYSTRAN: `["Binaries","Source"]`） |
| `tests` | 构建系统自带的测试（LAPACK 用 `ctest`，215 项） |
| `support_files` | 随语料携带的支撑文件（LAPACK 85 项） |
| `comment` | 人读说明（"onboarded from …"） |

---

## 4. `ALCorpora/benchmark/<NNN>-<name>/verification_plan.json` — 验证协议

`plan_version: 1`。顶层键（LAPACK 实测）：
`plan_version` / `target` / `protocol` / `cases` / `inputs` / `staging` / `run` /
`produced` / `golden` / `assertions` / `chains` / `report` / `summary` / `provenance` / `comment`。

### 4.1 `target`

| 字段 | 语义 |
|---|---|
| `kind` | `"product"`（单个可执行） / `"tree"`（整棵树，如 ctest） |
| `product` | `kind=="product"` 时的可执行名（`"nastran.exe"` / `"mystran"`） |
| `dirs` | 二进制所在目录列表（含 `{tree}` 模板） |

**纪律**：`target` 按 `kind` 分派——`tree` 语料不得被猜出的 `<tree>/bin/<binary>` 覆盖。

### 4.2 `cases` — case 发现规则

三种 `kind`：

| kind | 字段 | 语义 |
|---|---|---|
| `one_per_dir` | `root`/`exclude`/`id.from`/`input.name`/`input.id_spelling`/`skip_without_input` | 每个子目录一个 case（NASTRAN：`${TREE}/verification` 减 `Archive`，case 名取 dirname，输入 `{stem}.inp`） |
| `case_list` | `root`/`deck_root`/`files`/`include`/`record` | 从一个清单文件读 case（MYSTRAN：`cases.txt`，`;` 分隔，字段位置由 `record` 声明） |
| `build_system_tests` | `tests` | 用构建系统自带测试（LAPACK：`protocol.tests` → ctest） |

`cases.record`（MYSTRAN）逐字段：`sep`/`comment`/`types`/`deck`/`group_by`/`selector`/
`operation`/`expected`/`tolerance`——声明清单每列的含义与分组键。

### 4.3 `run`

| 字段 | 语义 |
|---|---|
| `kind` | `"process"`（跑一个进程） / `"suite"`（跑 ctest 等） |
| `argv` | 命令行模板，占位符 `{target}`/`{input.name}` |
| `cwd` | 工作目录模板（`{work}` / `{target}`） |
| `exit_accept` | 可接受的退出码列表（NASTRAN `[0,2]`，MYSTRAN `[0]`） |
| `case_timeout_s` | 单 case 超时 |
| `jobs` | （suite）并行度（LAPACK `8`） |

### 4.4 `golden` / `assertions`

- `golden.source` ∈ {`"reference_run"`, `"none"`}；`root` = `{origin}`；`path` = golden 路径模板。
- `assertions` 是列表，每项 `kind`：
  - `artifact`：断言 `path` 存在。
  - `text_lockstep`（NASTRAN/MYSTRAN）：`produced` vs `reference` 逐行锁步比较；
    `drop`（丢弃行正则）/ `mask`（掩码替换）/ `rtol` / `atol`。这是 diff 判定的执行体。
  - `self_report`（LAPACK）：从 suite stdout 解析自评表格；
    `section_pattern`/`total_label`/`reader.pattern`/`require_min`/`require_zero`。

### 4.5 `summary` / `report`

| 键 | 语义 |
|---|---|
| `summary.require_zero` | 必须为 0 的计数（`["diff","crash","timeout"]`） |
| `summary.require_min` | 最小值（`{"pass":1}`） |
| `report.repeats` | 重复次数 |

`provenance` 记录判据的**可信度来源**——NASTRAN 明确注明"对比的是同一 plan 下参考构建的输出，
证明的是稳定性而非正确性"。这是一条重要纪律：golden 由参考构建**同 plan**产生时，
只测稳定性。

---

## 5. `ALCorpora/.corpus-<NNN>/` — 入库暂存产物

入库（admission）过程中在 `ALCorpora/.corpus-<NNN>/` 落下的中间产物：

| 文件 | 语义 |
|---|---|
| `declaration.json` | 项目自身对"两次运行如何比较"的声明（易变行规则等），`_comment` 逐条记录实测依据 |
| `facts.json` | 项目自身对"运行需要什么环境"的声明（如 NASTRAN 的 `NASTRANHOME`/`NASTRANCFG`、80 字符缓冲约束） |
| `prepare-ops.json` | 幂等准备操作（最终并入 protocol 的 `prepare` 段） |
| `native-verify.sh` | 参考构建的验证脚本（跑遍 `verification/D*`、`T*` 的 `.inp`） |

`facts.json` 的 schema 因语料而异，顶层键是**领域名**（NASTRAN:`preparation`；
goldenChain:`artifact`+`chains`；goldenField:`artifact`+`field_model`）。它是
**可扩展的 keyed 文档**，不是固定 schema。

---

## 6. `f2c_state.json`（构建树里）— EDD 系统状态

**只有 `edd_loop.py` 可写**（AGENTS.md：手工编辑会致状态错乱）。schema 极简：

| 字段 | 类型 | 语义 |
|---|---|---|
| `stem_status` | `Dict[str,str]` | `stem → 状态串`。键是 protocol 的 `stem`（相对源树路径，带扩展名，如 `"mis/a42a8.f"`） |
| `updated` | `str` | 最后更新时间戳（`"YYYY-MM-DD HH:MM:SS"`） |

状态串取值（由 `config.json` 的 `edd.*` 与 runner 判定）：
`PASS` / `WIP` / `BUILD_FAIL` / `CRASHED` / `DIFF` / `SLOW` / `TIMEOUT`。

规模实测：NASTRAN 1846 stem、LAPACK 6794 stem。

---

## 7. `todo_v2.yml`（本仓根）— TDD 待办

YAML，顶层是三个列表段 `open` / `done` / `skip`。文件头注释记录计数与生成器
（`generator: scripts_v2/test.py run`）。

每个 entry 的字段：

| 字段 | 类型 | 语义 |
|---|---|---|
| `id` | `str` | 唯一 id；测试类用测试名（`test_*` / `gap_*`） |
| `kind` | `str` | `e2e_single` / `e2e_multi` / `unit` / `codegen_check` / … |
| `created` | `str` | 时间戳 |
| `stem` | `str` | （gap 类）失败所在的 stem |
| `fail_type` | `str` | （gap 类）`BUILD_FAIL` / `DIFF` / … |
| `configs` | `List[str]` | （gap 类）失败的配置集合，如 `["i8_ifort","i8_gfortran"]` |

`id` 前缀纪律：`test_` 是已存在的测试，`gap_` 是 EDD 提炼出的最小复现。
`tdd_loop.py` 取第一个 `open` entry 修复。

---

## 8. `benchmarks/history/<stamp>_<rev>[_label]/` — 版本归档

`scripts_v2/archive_state.py` 产出的目录，捕获一次 gate 运行的**全部状态**：

| 成员 | 语义 |
|---|---|
| `META` | 元数据 JSON（见下） |
| `<proj>_cpp_candidates.tar.zst` | 生成的 C++ 快照 |
| `<proj>_f2c_state.json` | 该次运行的 stem 状态表 |
| `src.tar.zst` | 编译器 `src/`（含 runtime 头） |
| 二进制（`mystran_curr` 等） | 被实际度量的产物 |
| `uncommitted.diff` | 脏树时的差异（脏树无 commit id） |

`META` 的字段：

| 字段 | 语义 |
|---|---|
| `revision` / `branch` / `label` / `archived_at` | 版本标识 |
| `dirty_worktree` | 是否有未提交改动 |
| `artifacts` / `missing` | 归档的二进制清单 / 缺失项 |
| `timings` | `{gate, <proj>_origin_s, <proj>_curr_s, <proj>_ratio}` |
| `source_state` | `{src_tracked_files, src_tree_sha256, head_commit_subject, head_commit_date, uncommitted}` |
| `sha256` | 每个二进制的 sha256 |
| `sources` | 每语料的 `{cpp_candidates_files, cpp_candidates_digest, cpp_candidates_tar_sha256, f2c_state_sha256, …}` + `_src` |

**身份纪律**：每个归档由**生成树的 digest** 与 **`src/` 的 digest** 寻址，不由 revision——
脏树根本没有 revision。`rebuild_from_archive.py` 物化时会重新抽取并核对 digest。

---

## 9. `progress_*.json` — 进度与依赖图（构建树里）

三个文件：

| 文件 | schema |
|---|---|
| `progress_ckpt.json` | `{clean: List[stem], suspect: List[stem], bad: List[stem]}` —— 检查点 |
| `progress_graph.json` | `{total:int, mode:str, layers:List[List[stem]], producers:…, edges:…}` —— 依赖图，flip 顺序由 `layers` 决定 |
| `progress_events.jsonl` | 每行一个事件 JSON，首行 `{"type":"init","total":…,"mode":…,...}` |

`mode` 实测 `"all_cpp"`；`layers` 是**拓扑分层**的 stem（同层内无依赖），
EDD 按层推进以保证被依赖者先转换。

---

## 10. `scripts_v2/data/driver_map/` — 驱动映射（flag 翻译表）

一族 JSON，把"捕获期 Fortran 命令行的 flag"翻译成"目标 C++ 命令行"。

### 10.1 `drivers/<name>.json` — 单个驱动

| 字段 | 语义 |
|---|---|
| `name` / `aliases` | 驱动名与别名（`g++` 的 aliases 含 `gcc`/`c++`/`g++-`） |
| `drop` | （SOURCE 侧）本驱动接受、但目标侧不理解或会**静默改变语义**的 flag —— 必须丢弃 |
| `keep` | （TARGET 侧）目标驱动能理解的 flag |
| `structural_pair` / `structural_single` | 结构性 flag（带/不带操作数），如 `-o` / `-c` |
| `value_flags` | 操作数独立成元素的 flag（`-I`/`-D`/`-U`…） |
| `module_dir` | （Fortran）模块目录 flag（`-J`/`-fmoddir`） |
| `cpp_std` | （C++）`-std=c++17` |
| `runtime_flags` | 生成的 C++ 强制的 flag：`-fno-strict-aliasing` |
| `defines` | 本侧注入的宏（`-DF2C_COMPILER_GFORTRAN` / `-DF2C_ABI_GFORTRAN` / `-DF2C_FC_GFORTRAN`） |

`_role` 等 `_` 前缀键是文档键，非机器读。**SOURCE 侧与 TARGET 侧各有各的表**——
一个 flag 是"谁的属性"决定了它归哪张表。

### 10.2 `pairs/<from>-<to>.json`

| 字段 | 语义 |
|---|---|
| `from` / `to` | 驱动对 |
| `keep` | **派生**（两侧交集，写出以便审查） |
| `cpp_std` | 取自 TARGET 侧 |
| `defines` | 源侧注入的宏 |

**纪律**：pair 只携带"任一侧单独说不出"的事实；权威列表在 `drivers/`。

---

## 11. `tests/cache/` 与 `tests/blacklist.json`

| 结构 | schema |
|---|---|
| `tests/cache/<name>_<FC>_<mode>.txt` | 参考编译器（`ifort`/`gfortran`）× 宽度（`i4`/`i8`）下该测试的**标准输出**，即 DIFF 判定的 golden。**不是提交产物**：`tests/cache/` 被 `.gitignore:78` 忽略，`git ls-files tests/cache` 为 0（本次实测），由测试运行生成 |
| `tests/blacklist.json` | 已知不支持的语法模式清单。**只读**——用户独占控制，任何 agent 不得修改 |

---

## 12. 交叉引用

- 内核运行时对象（HIR / CppIR / PassContext / Symbol / AbiTarget）→ [`../kernel/`](../kernel/)
- 各结构的**生产者/消费者流程** → [`../edd.md`](../edd.md)（EDD 状态与 flips）、
  [`../protocol.md`](../protocol.md)（协议语义）、[`../tdd.md`](../tdd.md)（todo 流）
- 每个脚本的 flag → [`scripts.md`](scripts.md)
- 运行时头文件的类型/ABI 表 → [`runtime-and-abi.md`](runtime-and-abi.md)

---

*本文件的事实来源均为仓库里的真实文件与代码；样例取自 NASTRAN-95 / MYSTRAN / LAPACK 三个语料。
凡代码与样例冲突，以代码为准。*
