# 参考 — 脚本

> 主仓工具在 `scripts_v2/`，PDD 工具在 `ALCorpora/`。
> **规则**：绝不自己写批量构建/测试脚本（`AGENTS.md` "🛠 Script Reference"）。
> 本节以**代码现状**为准（`bench_cli.py`/`bench_suite.py`/`compare.py` **不存在**；
> `test.py` 无 `update` 子命令）。

---

## 1. 编译器前端

### `scripts_v2/run_pipeline.py`
入口，把仓库根插进 `sys.path` 后调 `src.pipeline.main`。
`python3 scripts_v2/run_pipeline.py <paths…> [options]`。
完整 flag 见 [`../01-getting-started.md`](../01-getting-started.md) §2。
关键：`--to-step/--from-step/--step`、`--int8/--real8/--fno-automatic`、
`--stop-after/--pass-filter/--bisect-limit/--debug-pipeline`、`--compile-commands`、
`--tree-root`。

---

## 2. 测试 / 回归

### `scripts_v2/test.py`
子命令 `list` / `run` / `report`。**没有 `update`**（`run` 默认就同步 `todo_v2.yml`）。
`run` flag：`names…` / `--filter` / `--suite <name|path>` / `--affected` /
`--base REV` / `--mode fast|matrix` / `--fc` / `-i {4,8}` / `--kind` /
`--cc` / `-v`。详见 [`../testing.md`](../testing.md) §2。
`--suite core` 读取 `tests/suites/core.txt`；`--suite families/M6a_proc_def`
读取对应里程碑解锁能力族清单。清单中任何未发现 stem 都会以 `NOT_FOUND` 拒绝运行。
`--affected` 依据 `tests/cache/impact_index.sqlite`（v2 规范化函数体倒排索引）选择改动函数覆盖到的 stem；
`--mode fast` 默认 gfortran i4（尊重显式 `--fc`/`-i`），`--mode matrix` 跑配置矩阵。

### `scripts_v2/build_test_suites.py` 与 `scripts_v2/build_impact_index.py`
前者按固定/自由格式 AST 划分 `tests/suites/families/` 里程碑解锁切片，并以 `--core`
默认在 `HEAD` 上采集全流水线分支覆盖构造 `core.txt`；`--rev` 指定基线，`--inventory` 指定内建清单，`--matrix` 指定语义矩阵。显式输入缺失或矩阵无候选时报错；默认矩阵不存在时跳过该保底。`tests/suites/impact_policy.json` 可配置核心文件、运行时映射与高风险用例，所列路径必须存在；
后者通过常驻多进程 in-process `coverage.py` 在基线修订版生成规范化函数体倒排索引，
仅在 `base` 修订版 `src/` 或测试源/`.branch` 变更时刷新（脏工作树改动不触发全量重建），
并将 conversion error 保守保留在 affected 集合中。

### `scripts_v2/test_perf.py`
对每个 `tests/perf/*.f` 测 Fortran 与 C++ 的**墙钟比 + cycle 比**。
flag：`--max-ratio`（默认 `inf` = 只看）、`--runs`（默认 5）、`--pin`、位置过滤子串。
判词 `FAIL` 当且仅当 `min(wall_ratio, cyc_ratio) > 阈值`。
gate 里 status-only。详见 [`../performance.md`](../performance.md) §2。

### `scripts_v2/util/check_determinism.py`
验证不同 `PYTHONHASHSEED`（`(0,1,2)`）下输出**逐字节相同**。见
[`../performance.md`](../performance.md) §6。

---

## 3. TDD

### `scripts_v2/tdd_loop.py`
flag：`--entry` / `--commit` / `--reopen` / `--max-iterations`（默认 100）。agent 由 `configs/config.json` → `configs/default_config.json` 的 `agent_roles` 决定（已移除 `--agent` CLI 参数）。
详见 [`../tdd.md`](../tdd.md) §2。

### `scripts_v2/util/agent_runner.py`
统一 agent 接口。从 `config.json["agent"]` 的 profile 构造命令
（`args` 是完整命令，首元素 = 可执行，`{prompt}` 占位）。
库用法：`from agent_runner import run_agent; run_agent(prompt, agent="opencode2")`。

---

## 4. EDD

### `scripts_v2/edd_loop.py`
`<start> -c <cfg> [options]`，`start ∈ {resume, reset, retry, allcpp}`。
flag：`-c/--config`、`--fresh`、`-k/--keep-going`、`--fix`、
`-i/--incremental`、`-s/--strategy`、`-m/--mode`、`--advance N`（agent 由 `configs/config.json` → `configs/default_config.json` 的 `agent_roles` 决定，已移除 `--agent`）。
详见 [`../edd.md`](../edd.md) §1。

### `scripts_v2/find_bad_apples.py`
大批量转换后**二分定位**破坏构建/基准的 stem。
flag：`-c/--config`、`--batches N`、`--target STATE…`、`--all-cpp`、`--resume`、
`--fix`、`-j`、`-m`（agent 由 `configs/config.json` → `configs/default_config.json` 的 `agent_roles` 决定，已移除 `--agent`）。流程伪代码见
[`../../docs/project/workflows.md`](../project/workflows.md) §4。

### `scripts_v2/build_plan.py`
把 `f2c_<name>.json` 变成**解析后的 plan**（其余运行只吃这个结果，不再回头读 config）。
它是"从同一份产物读单元与生成构建"的地方 —— 这正是转换器与构建器**不会分歧**的原因。
（它 docstring 说的两条被取代的通道：裸 `compile_commands.json` 只列被编译的，
`source_dirs` 扫描只答"目录里有什么" —— 那不是"构建编译了什么"。）

### `scripts_v2/protocol_variant.py`
由 Fortran 协议**派生** C++ 协议（`to_cpp` / `merge_variants`）。
`policy_flags` 排在最前、强制 flag 在后（last-wins），见 `:327-332`；
`optimize` 重映射在 `:338-342`。

### `scripts_v2/edd/generic_builder.py`
**一个构建器服务所有语料**。CLI：`[-b DIR] [-j N] [--clean] --mode debug|release
[--f2c-state PATH] [--cpp-candidates DIR] [--project-root DIR]`。
`DEFAULT_MODE_FLAGS`（`:57-61`）。见 [`../edd.md`](../edd.md) §6。

### `scripts_v2/edd/builder_seam.py`
`builder_for(cfg)`（`:120-135`）对**没有 `protocol` 的 config** `SystemExit(1)`；
`layout_from_config`（`:35-117`）把 config 键→`CorpusLayout`（**只在一处**）。

### `scripts_v2/edd/verify.py`
TDD/gap 的验证层：`verify_test_fails`、`verify_regression`（4 配置全 PASS）、
`run_full_regression` + `sync_todo_v2_from_results`。

---

## 5. 归档 / 重放

### `scripts_v2/archive_state.py`
flag：`--list` / `--list-sources` / `--prune N` / `--prune-behind TAG` /
`--rebuild-index` / `--root PATH` / `--no-sources` / `--label`。
写 `benchmarks/history/<stamp>_<rev>[_label]/`。见 [`../performance.md`](../performance.md) §5。

### `scripts_v2/rebuild_from_archive.py`
flag：`--rev` / `--archive` / `--newest` / `--project` / `--mode` / `-j` /
`--scratch`（默认 `/tmp/f2c_rebuild`）/ `--extract-only` / `--build-only` /
`--diff REV_A REV_B` / `--cat PATH` / `--list` / `--extra-fflags` /
`--extra-cxx-flags` / `--reset` / `--verify` / `--full`。
**注意**：`--flag=value` 形式是必须的（值本身以 `-` 开头，如 `-falign-functions=64`；
`--flag value` 会让 argparse abort）。见 [`../performance.md`](../performance.md) §5。

---

## 6. 主仓根

### `regression_test.sh`
TEST 1 = `test.py run`（阻塞）；TEST 2 = `test_perf.py --max-ratio inf`（status-only）；
TEST 3+ = 逐语料 `edd_loop.py allcpp --mode release`（阻塞，**发现式**）；
末尾 `archive_state.py`。全输出 tee 到 `regression_test.sh.log`。见 [`../edd.md`](../edd.md) §9。

### `scripts_v2/build_nastran_manual.sh`
纯 Fortran 构建 NASTRAN-95 的 bash 脚本。flag `-r/--release`、`-c/--clean`、
`-b/--build-dir DIR`。输出 `<build_dir>/bin/nastran`。
flags：`gfortran -g -w -fno-range-check -fno-automatic -fcray-pointer
-fallow-argument-mismatch -fallow-invalid-boz`（debug，release 加 `-O2 …`）。

### `config.json`
流程 prompt 模板 + 调优。键：`prompt`（`tdd` / `error_to_test` /
`error_to_test_baseline` / `commit_fix` / `commit_gap`）、`edd`
（`retry_reset_states` / `fix_trigger_states` / `max_fix_attempts` /
`max_verify_retries` / `agent_timeout_min`）、`agent`（profile 数组）。
详见 [`../../docs/reference/scripts.md`](scripts.md)（该节基本仍准确）。

---

## 7. `scripts_v2/util/` 其它工具

| 脚本 | 作用 |
|---|---|
| `f2c_diff.py` | Fortran/C++ stdout **逐字符**比较（CTest diff 用它） |
| `f2c_check.py` | codegen_check 的断言执行器（grep 生成的 `.cpp`/`.h` 里的 `C CHECK:`） |
| `verify_behavior.py` | 行为验证工具 |
| `check_pass_metadata.py` | 检查 pass 的 `requires`/`produces`（CI 风格） |
| `check_no_scratch_debris.py` | 检查 scratch 残留 |
| `check_type_checking_runtime.py` | 检查运行时 import |
| `check_width_threading.py` | 检查宽度（i4/i8）线程 |
| `audit_hotspots.py` | 按**测得的 bug 密度**给审计排序（分数 = `fix_count*2 + touch_count`） |
| `git_utils.py` / `sort_f2c_state.py` | git 助手 / 状态排序 |

---

## 8. ALCorpora 工具

### `ALCorpora/bench.py`
工具**总入口**，每个子命令一个原子 op：
`extract, capture, cases, fetch, tree, wipe, plan, verify, evidence, row, admit`
（派发表 `:477-489`）。见 [`../protocol.md`](../protocol.md) §7。

### `ALCorpora/admit.py`
入库流程（首次 `main` / 重入 `_readmit`），**先真跑一遍再抽协议**；
失败时打开一个 **seam** 由 agent 回答。见 [`../protocol.md`](../protocol.md) §7。

### `ALCorpora/alcorpora/verify/cli.py`
**跑验证协议**（`verification_plan.json`）。flag：`build_dir`（位置）、
`--case/-t`（可重复，自动含重启前置）、`--origin/-b`、`--protocol`、`--tree`、
`--exe/-x`、`--jobs/-j`、`--list`。
**exit 0 = plan 自己的 summary 被满足，1 = 不满足，2 = 崩溃**。

> ⚠️ 这是**从 `scripts_v2/edd/bench_cli.py` 搬过来**的（`docs/reference/scripts.md:107-158`
> 仍指向旧位置）。调用方（`isolate_stem_check.py`、`build_nastran_manual.sh`）
> 依赖它的 exit 契约。

### `ALCorpora/alcorpora/verify/` 其余
`compare.py`（比较原语：normalize/numclose/lockstep/field_lockstep）、
`counts.py`（`BenchCounts`：**zero seen ≠ zero failed**）、`reference.py`
（origin/golden 机制）、`suite.py`（**唯一**把 plan 变成一次运行的代码）、`log.py`。
