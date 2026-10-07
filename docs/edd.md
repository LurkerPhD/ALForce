# EDD 层 — 增量替换引擎

> EDD = **Error-Driven Development**。在一个真实项目上**逐 stem** 把 Fortran 换成 C++，
> 每个替换都跑 build + benchmark 验证；失败隔离成最小复现。
> 引擎在 `scripts_v2/edd_loop.py` + `scripts_v2/edd/`。
> **EDD 绝不修改 `src/`。**
>
> 逐模块的伪代码/流程图见 [`project/workflows.md`](project/workflows.md)。

---

## 1. CLI

`scripts_v2/edd_loop.py:48-83`。**第一个位置参数 `start` 是子命令**
（不是 flag），布尔在这之后派生：

| `start` | 含义 | 内部 |
|---|---|---|
| `resume` | 从保存的 `f2c_state` 继续 | `args.resume` |
| `reset` | 所有 stem → TODO，从头转 | `args.reset` |
| `retry` | 非 PASS 的 stem → TODO 再继续 | `args.retry`（隐含 resume） |
| **`allcpp`** | **所有 stem 视为 PASS，整树当 C++ 构建 + 基准** | `args.all_cpp` |

**接受门禁用的就是 `allcpp`**（见 §5）。

选项（`edd_loop.py:44-75`）：

| 选项 | 含义 |
|---|---|
| `-c/--config PATH` | 语料 config（默认 `f2c_nastran95.json`） |
| `--fresh` | 先清空 `target_dir` |
| `-k/--keep-going` | 失败后继续 |
| `--fix` | FAIL/DIFF/TIMEOUT 时自动修复单 stem（见 §7） |
| `--agent PROFILE` | agent profile（`config.json["agent"]`） |
| `-i/--incremental` | 保留 `.o` |
| `-s/--strategy clean\|overwrite\|rotate` | 构建策略，默认 `overwrite` |
| `-m/--mode debug\|release` | **默认 `debug`**（gate 必须显式 `--mode release`） |
| `--advance N` | 处理 N 个 stem（`-1` 不限） |

**没有 `--jobs` 选项**：`args.jobs = runner._resolve_jobs(None)`（`edd_loop.py:93`），
策略是"每个逻辑核"（`scripts_v2/edd/runner.py:463-483`）。

config 以 `resolve_plan_now=False` 载入（`:89`），因为某些语料（LAPACK）的 plan
要从**参考构建**产出的 compile database 解析 —— 解析推迟到
`edd_resolve_plan` 模块，在 build 与 convert 之间（`scripts_v2/edd/modules/edd_mods.py:170-195`）。

---

## 2. flip：一次构建取 `.f` 还是 `.cpp`

一个协议可能为**同一个 stem** 带**两条** entry（Fortran 源 + 它生成的 C++），
由**状态表**决定**这次构建**编译哪一种。`flip` 就是把这个 `(protocol, state)` 变成
**单一形态协议**的纯函数。代码：`scripts_v2/edd/flip.py`。

关键定义：

| 名字 | 位置 | 含义 |
|---|---|---|
| `CONVERTED_STATES = ('PASS','WIP')` | `flip.py:26` | "这个单元已转换"的**唯一**定义 |
| `variants_of(protocol)` | `:33-38` | `{stem: {language: entry}}` |
| `_tail_key(text)` | `:41-48` | 比较键：basename、去扩展名、小写 |
| `_state_for_stems` | `:51-68` | 状态键可能指**多个** stem（`lsame` 存在于两个 product） |
| `object_name_for(stem, language)` | `:71-78` | `'<stem>.cpp.o'` vs `'<stem>.f.o'`（两形态**不许同名**） |
| `reconcile_state(protocol, state)` | `:90-134` | 把**不可达**的转换降回 TODO（迭代到不动点）：一个转换单元不再产 `.mod`，所以它 `use`r 还是 Fortran 时不能转 |
| `select(protocol, state)` | `:157-192` | 每个 stem 取哪一形态 |
| `closure_violations` | `:195-221` | 仍是 Fortran 的单元，其 module 由已转换的单元提供 → 违规 |

flip 在哪被调用：`GenericBuilder._generate` →
`flip.reconcile_state` → `flip.select` → `flat_cmake(selection.as_protocol(...))`
（`scripts_v2/edd/generic_builder.py:390-428`）。

---

## 3. 状态表 `f2c_state.json`

`scripts_v2/edd/state.py:15-26` 的 `StemState`：

```
PASS       该 stem 的 .cpp 已通过构建+基准
WIP        正在构建/验证
TODO       尚未处理
BUILD_FAIL .cpp 编译失败(旧名 FAIL)
DIFF       基准数值不一致
TIMEOUT    基准超时
SLOW       基准过慢
CRASHED    基准崩溃
F2C_FAIL   转换管线本身失败
```

成功路径 `TODO → WIP → PASS`；失败路径 `TODO → WIP → BUILD_FAIL | DIFF | TIMEOUT |
SLOW | CRASHED`，或 `TODO → F2C_FAIL`。

文件格式：`{"stem_status": {<key>: <value>}, "updated": <ts>}`
（`state.py:121-128`），位置 `<target_dir>/f2c_state.json`（`edd/context.py:35`）。
`load_state`（`:109-118`）过滤虚拟键 `baseline/baseline`（`:70`）并把旧名
`FAIL → BUILD_FAIL` 归一（`:64`）。

**⚠️ `f2c_state.json` 是系统状态 —— 绝不手工编辑。**
只有 `edd_loop.py` 可以更新它（`AGENTS.md` §6）。手工改会导致：edd loop 跳过/处理错文件；
错误的 PASS 标记 → 用未测试的 C++ 构建。**若损坏，唯一合法修法是删掉让
`edd_loop.py --reset` 重建。**

选 stem 的顺序：`decision.select_next_stem`（`edd/decision.py:33-42`）——
TODO/WIP 优先，BUILD_FAIL 仅作后备，**F2C_FAIL 永不被循环自动重试**；
MODULE 生产者只有在**全部**消费者 PASS 后才可选（`decision.unconvertible_producers`，
`:105-144`）。

分类：`decision.classify`（`:45-54`）= 构建失败 → `BUILD_FAIL`；否则有 `fail_details` →
按标记解析（`TIMEOUT`/`CRASHED`/`FAIL`→`DIFF`/`DIFF`/`SLOW`，默认 `DIFF`）；否则 `PASS`。

---

## 4. allcpp 基线

`allcpp` 的机制（`scripts_v2/edd/modules/edd_mods.py:204-272`）：

1. `edd_load_state` 把所有 stem 设 `PASS`（`:217-220`）；
2. `EddContext.is_baseline()` 在没有 WIP 时为真（`edd/context.py:91-92`），
   于是 `main_branch` 取 **baseline** 分支：`bl_setup → bl_build_bench →
   bl_classify → bl_apply`；
3. `bl_build_bench`（`:301-321`）：`bl_n_pass == 0` → 纯 Fortran `_build_fort`；
   否则（全 PASS）→ `build.build_and_bench(ctx)` 做整树 C++ 构建；
4. `bl_classify`（`:324-341`）：`decision.classify(...)` —— **明确不数输出文本里的标记**
   （"一个从没跑过的基准不能判绿"，`:328-332`）；
5. `bl_apply`（`:344-374`）：非 PASS 基线 → **abort**；PASS 基线 → 没有 TODO stem 可推，
   `_mark_unconvertible` 后 `EXIT`。

`--mode release` 决定 flags：`ctx.fflags, ctx.cxxflags = builder._get_flags(mode)`
（`edd/context.py:64`）→ 声明了 `mode_flags[mode]` 就用它，否则用 `DEFAULT_MODE_FLAGS[mode]`
（`edd/generic_builder.py:314-319`）。

---

## 5. gate 怎么判 PASS / exit 0

**存在两条**判词路径，**别混**。

### (a) all-C++ 语料 gate —— `regression_test.sh` / `run_gate_all.sh` 调用

`edd_loop.py` **除非流程返回 `ABORT` 否则 exit 0**（`edd_loop.py:110-114`）。
`ABORT` 来自：baseline 判词 ≠ PASS（`edd_mods.py:352-355`）；
plan 解析不出（`:184-192`）；origin 构建失败（`:276-279`）。

baseline 判词 = `decision.classify(bl_ok, bl_fail_details, bc)`：
**PASS 当且仅当构建成功且 `fail_details` 为空**（`decision.py:45-54`）。

`fail_details` 来自 `bench.extract_fail_details`（`verify/build.py:138`），
定义在 `ALCorpora/alcorpora/verify/reference.py:215-222`：收集以
`CRASHED/TIMEOUT/SLOW/FAIL ` 开头的行；若没有而 `not bench_ok`，合成 `'DIFF (unknown)'`。
所以**被判不 ok 的基准一定产生非空 fail_details → 非 PASS → ABORT**。

**判词的权威是语料自己的表，不是 ctest 的出口码**（`regression_test.sh:13-28`）：

| 语料 | 判官 |
|---|---|
| 014 LAPACK | driver 表里的 `numerr`/`otherr`（LAPACK + BLAS 两段都要 0）；**不是** "215/215 passed" |
| 012 NASTRAN-95 | 132 个验证 deck，与 golden 比对 |
| 013 MYSTRAN | 488 个验证 deck，自己的 runner |

### (b) `test.py`/runner gate —— TEST 1 与 TDD 验证

契约（`scripts_v2/edd/runner.py:7-8`）：任何
`FAIL/DIFF/TIMEOUT/BUILD_FAIL/NOT_FOUND` → 非零。
**"fail closed" 规则**：只有 ctest 记录为 `PASS` 才算 PASS；
**无法解析的判词默认 `BUILD_FAIL`**（`runner.py:1063-1068`）；
codegen-check/runtime 测试没有判词 → `BUILD_FAIL`，不是 PASS（`:1075-1087`）。
这条防止一个 segfault 的探针报绿。

---

## 6. 构建器怎么做到语料无关

`scripts_v2/edd/generic_builder.py`。docstring `:1-20`：一个语料由**纯数据**描述
（协议 + 部署事实），不从语料目录 import 任何东西。

- **默认 flags** —— `DEFAULT_MODE_FLAGS`（`:57-61`）：
  - `debug`: `-O0 -g` / `-O0 -g -std=c++17`
  - `release`: `-O2 -fno-automatic` / `-O2`
  - `relwithdebinfo`: `-O2 -g -fno-automatic` / `-O2 -g`
- **`policy_flags`**：语料在 config 里声明，**排在强制 flag 集之前**（last-wins，
  `scripts_v2/protocol_variant.py:327-332`）——这样语料无法覆盖生成码必需的东西。
- **生成**：`_generate`（`:390-428`）载入 Fortran 协议 → 用
  `protocol_variant.to_cpp` **派生** C++ 协议（不读）→ `flip.reconcile_state` →
  `flip.select` → `flat_cmake(...)`。
- **构建**：`_build_fort`（纯 Fortran）/ `_build_mixed`（每个 stem 按状态取形态）。
- **false-clean 守卫**：`_stem_compiled_as_cpp`（`:553-582`）**用对象文件回答**：
  找 `.o`（两种命名规则）+ 检查它不比候选 `.cpp` 旧 —— 不靠推理。
- **孤儿对象清理**：`_clear_stranded_objects`（`:497-519`）。
- **seam**：`scripts_v2/edd/builder_seam.py:120-135` 对没有 `protocol` 的 config
  `SystemExit(1)`；`layout_from_config`（`:35-117`）把 config 键→`CorpusLayout` **只在一处**。

---

## 7. `--fix`：EDD 的修复子流程

当单 stem 失败且 `--fix` 命中触发状态时，`stem_apply_fail` 调起 `fix_flow`
（`scripts_v2/edd/modules/error_to_test_mods.py`）：

```
et_ctx_prepare   失败簿记;超 max_fix_attempts → giveup
loop[extract_loop, max_iter=max_verify_retries]:
    et_agent           调 error-to-test agent 生成最小 gap 测试(tests/ 下)
    et_verify_a        agent 不得动保护路径(tracked tests/src/NASTRAN/build_nastran)
    et_collect_tests   只收未跟踪的 tests/ 新文件,按格式梯子分类
    et_verify_structure    e2e_multi 需 CMakeLists/f2c_convert.txt
    et_verify_fortran_safe 硬守门:.f 不得含 /* (破坏 gfortran -cpp)
    et_verify_fails    gap 必须在 alforce 上 FAIL;Fortran 参考必须能跑
    et_commit          脚本侧提交 gap 测试 + 注册 todo_v2.yml (open)
et_check_extracted
et_tdd               调 tdd_loop.py 清空 todo_v2.yml(即 TDD 全流程)
et_verify_tdd
edd_reconvert        src/ 变了 → 重跑 f2c 转换全部 PASS+WIM stems
```

触发状态在 `config.json` 的 `edd.fix_trigger_states`（见 [`reference/scripts.md`](reference/scripts.md)）。
细节见 [`tdd.md`](tdd.md) §2 与 [`../docs/project/workflows.md`](project/workflows.md) §3.5。

---

## 8. 语料 config `f2c_*.json`

三份 config 把协议接上本机。键（`scripts_v2/edd/config.py:65-131` 与 `builder_seam`）：

| 键 | 含义 |
|---|---|
| `tree_root` | 构建树目录（相对 config 目录解析） |
| `protocol` | 协议 JSON 路径 |
| `binary_name` | 单产物语料的 exe 名 |
| `driver_pair` | 链接驱动器对（`scripts_v2/data/driver_map/pairs/`） |
| `object_rule` | 对象命名规则（默认 `source_name`；NASTRAN-95 声明 `stem`） |
| `cpp_root` | 转换输出根（`${TREE}` 锚） |
| `runtime_include` | **含 `runtime/` 的目录**（必须是仓库 `src/`）；缺则 `ProtocolError` |
| `policy_flags` | 每个转换单元额外 flag |
| `include_dirs` | 额外 include |
| `target_dir` | 流程的构建/目标目录 |
| `pipeline_args` | f2c 管线参数 |
| `origin_instance` | 语料自己的 origin 构建名 |
| `optimize`（仅 LAPACK） | 源 `-O` 级 → 转换 C++ 的重映射（`{"-O2":"-O3"}`） |

**三语料都声明** `"policy_flags": ["-falign-functions=64", "-DF2C_NO_BLAS"]`
（`f2c_mystran.json:9-12`、`f2c_nastran95.json:10-13`、`f2c_lapack.json:9-12`）。
`-DF2C_NO_BLAS` 是运行时的**真开关**（`src/runtime/array_intrinsics_v2.h:179`）：
定义了就走**便携 ikj 内核**，否则走 CBLAS 路径。**三个语料都不链外部 BLAS**
（`AGENTS.md` "MATMUL: why the corpora do NOT link a BLAS"）。

`discover_configs`（`config.py:148-189`）发现**所有**带 `tree_root` 的 `f2c_*.json` ——
这就是让 gate **语料无关**的机制：新上语料只要 config 存在就**立即被 gate**。

---

## 9. `regression_test.sh` / `run_gate_all.sh`

`regression_test.sh` 逐步：

1. `set -u`；`cd "$(dirname "$0")"`；`exec > >(tee regression_test.sh.log) 2>&1`（全输出入一份 log）。
2. **TEST 1**：`python3 scripts_v2/test.py run`（**阻塞**，失败即 abort 整个回归）。
3. **TEST 2**：`python3 scripts_v2/test_perf.py --max-ratio inf`（**status-only，永不阻塞**）。
4. **TEST 3+**：**逐语料发现**（不写死）—— 从 `discover_configs()` 读
   `(cfg_path, corpus_id)` 对，对每个跑 `edd_loop.py allcpp --mode release -c <cfg>`
   （**阻塞**）。新语料一有 config 就被 gate。
5. **归档**：`python3 scripts_v2/archive_state.py --label "$(git rev-parse --short HEAD)"`
   （可失败而不影响 gate）。
6. 结束 banner，`exit 0`。

`run_gate_all.sh` 更简单：**顺序**（绝不并发）跑 `for c in lapack nastran95 mystran`，
每个 `edd_loop.py allcpp --mode release -c "f2c_$c.json"`，`echo "${c}_GATE_EXIT=$?"`。

**并发禁令**：两个 gate 同时跑会**伪造 DIFF**（共享机器 + 时序敏感基准，
`run_gate_all.sh:1-4`）。

---

## 10. 待确认

- `scripts_v2/edd/stem.py` 的 docstring 让人以为它是状态机 —— 实际它只是薄 helper
  （`_print_result` / `_copy_curr_to_latest`）。状态机在 `state.py`。
