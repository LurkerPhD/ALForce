# ALForce 工具脚本层（scripts_v2 工具 / 归档 / 重建 / 事实 / 计划 / 协议变体 / util）逐行设计文档

> 目标读者：完全不了解本项目的 agent。
> 结论纪律：本文每条论断都以**代码本身**（函数体、分支、常量表、argparse 定义）为依据，并附
> `相对路径:行号`。凡 docstring/注释与代码不一致处，本文以代码为准，并显式标注
> 「注释云云，代码未证实」。凡无法从代码确定处标注 `待确认`。
>
> 本文只描述 **scripts_v2/ 下的工具脚本**：测试运行器、性能运行器、TDD 循环入口、
> 归档/重建、编译事实、构建计划、全 C++ 扫描、协议变体、管线入口，以及 `util/` 与
> `data/driver_map/`、`util/corpus_setup/` 的各辅助模块。
> 编译管线本体（`src/`）不在本文范围；涉及 `src/` 时只点到调用边界。

---

## 0. 总览与分层

### 0.1 脚本清单

| 脚本 | 行数 | 一句话职责 | 主要入口 |
|---|---|---|---|
| `scripts_v2/test.py` | 328 | 回归测试运行器 CLI（list/run/report） | `main()` `scripts_v2/test.py:280` |
| `scripts_v2/test_perf.py` | 259 | `tests/perf/*.f` 的 wall/cycle 比值最小复现 | `main()` `scripts_v2/test_perf.py:204` |
| `scripts_v2/tdd_loop.py` | 96 | TDD 修复循环 CLI 入口（flow 组合） | `main()` `scripts_v2/tdd_loop.py:36` |
| `scripts_v2/archive_state.py` | 782 | 把一次构建的**完整状态**归档进 `benchmarks/history/` | `archive()` `scripts_v2/archive_state.py:468` |
| `scripts_v2/rebuild_from_archive.py` | 602 | 检视/重建/手改归档版本的**唯一**工具 | `main()` `scripts_v2/rebuild_from_archive.py:503` |
| `scripts_v2/compile_facts.py` | 600 | 把三种输入折叠成一份 `CompileFacts`（编译事实权威） | `build_compile_facts()` `scripts_v2/compile_facts.py:306` |
| `scripts_v2/build_plan.py` | 342 | 语料 config → 已解析计划（sources/flags/tree_roots） | `resolve()` `scripts_v2/build_plan.py:186` |
| `scripts_v2/full_cpp_sweep.py` | 238 | 全 stem 置 C++ 后整体构建，逐根因修编译错误 | `main()` `scripts_v2/full_cpp_sweep.py:163` |
| `scripts_v2/protocol_variant.py` | 797 | 由纯 Fortran 协议推导纯 C++ 协议（映射表驱动） | `to_cpp()` `scripts_v2/protocol_variant.py:685` |
| `scripts_v2/run_pipeline.py` | 21 | 管线 CLI 薄入口，设置 `sys.path` 后调 `src.pipeline.main` | `run_pipeline.py:18-21` |

### 0.2 依赖方向（谁调用谁）

- `test.py` 不实现任何构建逻辑，全部委托给 `edd/runner.py`、`edd/progress.py`、
  `edd/verify.py`、`edd/todo_v2.py`（`scripts_v2/test.py:27-33`）。
- `tdd_loop.py` 委托给 `edd/mod.py`（flow 框架）与 `edd/modules/tdd_mods.py`（模块注册）
  （`scripts_v2/tdd_loop.py:31-33`）。
- `archive_state.py` / `rebuild_from_archive.py` 从 `edd.config.discover_configs` 发现语料，
  从 `build_plan` 取实例名常量（`scripts_v2/archive_state.py:82-84`，
  `scripts_v2/rebuild_from_archive.py:83-84`）。
- `build_plan.resolve` 又调用 `compile_facts.build_compile_facts` 与
  `compile_facts.facts_from_pipeline_args`（`scripts_v2/build_plan.py:279-296`）。
- `full_cpp_sweep.py` 调用 `edd.reconcile` / `edd.state` / `edd.context` / flow 框架
  （`scripts_v2/full_cpp_sweep.py:42-48`）。

**单一权威（AGENTS.md 规则 8）在本层的体现**：`CompileFacts`（compile_facts.py）是编译事实的
唯一权威；`build_plan.resolve` 只解析一次语料计划并挂到 `cfg`，其后的代码只读计划
（`scripts_v2/build_plan.py:186-202`、`scripts_v2/build_plan.py:320-336`）；归档与协议映射都从
**同一结构**推导，绝不各自另建集合。

---

## 1. `scripts_v2/test.py` — 测试运行器 CLI

> **⚠️ 调度内核已换。** CLI、子命令、屏幕输出、`todo_v2.yml` 读写不变；`run` 仍经
> `edd.runner.run_all`（唯一入口，edd/tdd 门禁与测试的 monkeypatch 都挂在它上面），
> 由它按 kind 分派：**unit 走进程内 pytest**（永不被缓存），其余构建型测试交给
> `flow.run.run_all`（同签名、同 `RunResult` 类型），过时判定整体交给 CMake/Ninja。
> 见 `docs/testing.md §7` 与 `scripts_v2/flow/README.md`。

### 1.1 入口与子命令

`main()`（`scripts_v2/test.py:280-324`）用 `argparse` 建子命令 `list` / `run` / `report`
（`scripts_v2/test.py:282-307`）。**无子命令时默认执行 `run`**，并把各 `args` 字段补成默认值
（`scripts_v2/test.py:310-323`）——由代码证实：`update`
子命令在 argparse 中不存在，全量跑 + 增量同步 `todo_v2.yml` 是 `run` 的默认行为。

退出码契约：任一 `FAIL/DIFF/TIMEOUT/BUILD_FAIL/...` → 非零（`scripts_v2/test.py:138-216` 的
`return 1 if _report(...) else 0`；`BAD_STATUSES` 定义在 `:37-39`）。docstring 云云「v2 契约
取代 v1 的模糊行为」（`:14-16`），代码证实的部分只是：`run`/`report` 在存在坏结果时返回 1。

### 1.2 全部 flag（逐个）

`run` 子命令（`scripts_v2/test.py:287-304`）：

| flag | 类型/取值 | 默认 | 语义（代码位置） |
|---|---|---|---|
| `names` | 位置参数，`nargs='*'` | `[]` | 显式测试名列表，成为 `tests`（`:162` `tests = args.names or None`） |
| `--filter` | str | `''` | 子串过滤（大小写不敏感）：`[t for t in all_t if args.filter.lower() in t.lower()]`（`:163-165`）；若同时给了 `names`，再取交集（`:166-167`） |
| `--fc` | str | `None` | 传给 `runner.run_all(fc=...)`；`None` = 两个编译器（`:290`、`:194`） |
| `-i` | `{4,8}` | `None` | 整数宽度；`None` = 两种（`:291-292`） |
| `--purge` | store_true | `False` | 清空全部 `build_test_v2_*`（**原子**：先改名再删，见 §1.4a） |
| `--mode`/`-m` | `{debug,release,d,r}` | `release` | 构建类型（`:296-297`） |
| `--kind` | `runner.ALL_KINDS` 之一 | `None` | 只跑该 kind（`:298-300`）；若选空集则打印黄字并 `return 0`（`:171-174`） |
| `--cc` | str | `g++` | C++ 编译器（`:301`） |
| `-v`/`--verbose` | store_true | `False` | 每测试一行进度（`:302-303`） |

`list` 无 flag（`:284`）。`report` 无 flag（`:306`）。

### 1.3 输入/输出

**读**：`tests/` 目录树（经 `runner.discover_tests()`）、`todo_v2.yml`
（`TODO_PATH = PROJECT_ROOT / 'todo_v2.yml'`，`:35`）、`tests/blacklist.json`（runner 内）、
`tests/cache/0_fingerprints.yaml`（runner 内）。
**写**：`tests/cache/0_fingerprints.yaml`（`runner.save_results`）、
`todo_v2.yml`（增量同步）、以及 `--purge` 时对 `build_test_v2_*` 的删除
（**原子**：先改名成 `.purging-<pid>` 再删，见 §1.4a）。

### 1.4 核心算法要点

**(a) 单写者锁 + 构建目录的原子清理。**
每次 `run` 先取构建锁（`edd/lock.py`：`flock(LOCK_EX|LOCK_NB)`
锁 `PROJECT_ROOT/.test_build.lock`）——另一个 `test.py run` 或 edd/tdd 门禁在跑就
**当场拒绝**（exit 1），不排队；非阻塞 + 内核随进程释放 ⇒ 不会死锁、无陈旧锁。
`purge_build_dirs(force=args.purge)` **只在 `--purge` 时**删：先 `os.rename` 成
`build_test_v2_*.purging-<pid>`，再删该改名树（rename 是单系统调用，规范名要么完整、要么
消失，绝不留半截目录）；残留改名目录每次 run 开头扫掉。
> **历史**：曾有一层**条件** purge（测试集变了才删，读每个 build dir 的
> `.test_list.snapshot`）。已删除——测试集变化现在由 flow 的 configure 指纹自行触发重配，
> 第二套更粗的规则只会**四个配置一起删**且非原子（半截目录 → 下一轮误判"没变" → 永不重建）。


**(b) todo 校验先于覆盖**：`cmd_run` 开头 `todo_v2.parse(TODO_PATH)`，格式错则打印并
`return 1`，绝不覆盖（`:155-160`）。

**(c) 计时**：`_print_phase_times`（`:246-268`）打印各相位墙钟与占比（marks 存绝对
`monotonic()`，第一段从 `t0` 起算，见 `:255-257`）；`_print_kind_times`（`:219-243`）按
kind 统计「首启到末完成窗口」与「逐测试 elapsed 之和（work）」，并按窗口降序（`:240`）。

**(d) 结果展示策略在 `edd/progress.py`**：`_report`（`:122-135`）有 live progress 时调
`prog.finish(results)`，否则 `progress.summary_table(results)`（`:131-134`）。

### 1.5 与其它脚本/引擎的耦合点

- `runner.discover_tests` / `runner.run_all` / `runner.save_results`
  （`:194-198`）。
- `runner.classify_test` 用于 `--kind` 与按 kind 统计（`:170`、`:189`）。
- `verify.sync_todo_v2_incremental(results)`（`:207`）——每次 `run`（无论全量/部分）都同步
  todo 表。
- `progress.TestProgress`（`:111`）、`progress.summary_table`（`:134`）。

---

## 2. 测试运行内核 `edd/runner.py`（test.py 的实际实现）

> **⚠️ 本节描述的是旧实现（2026-10 前）。** `test.py run` 的构建路径现在由
> `scripts_v2/flow/`（CMake-native，见其 `README.md` 与 `docs/testing.md §7`）驱动：
> 指纹表、结果缓存、`-R` 运行集正则、CMake configure 指纹这一整套过时机制已被
> **一张 CMake 依赖图 + `verdict.txt` 构建产物**取代。`runner.py` 仍然存在，并且仍是
> 唯一入口 `run_all` 的家——但它只负责**按 kind 分派**：unit 由 `_run_unit_test`
> 在进程内跑 pytest（永不被构建图剪成旧判定），构建型测试转交 `flow`；它自己
> 保留的发现/分类/黑名单（`discover_tests` / `classify_test` / `load_blacklist` /
> `intel_env`）与结果落盘（`save_results`）仍被复用，旧的 `_run_configs` /
> `_fingerprint` 构建路径已不再被 `run_all` 调用。本节保留，是为了解释 flow
> 取代了「什么」以及「为什么」。

> 本节不属于题目“必读源码”，但 `test.py` 的全部语义都落在这里，且题目的「重点深挖」条目
> （测试发现、4 配置、缓存、DIFF 判定）都在此文件，故必须覆盖。

### 2.1 测试发现

**固定目录常量**（`scripts_v2/edd/runner.py:32-72`）：

| 常量 | 值 | 含义 |
|---|---|---|
| `SINGLE_DIR` | `tests/e2e_single` | 单文件 e2e |
| `CODEGEN_CHECK_DIR` | `tests/codegen_check` | 单文件 codegen 断言 |
| `MULTI_CHECK_DIR` | `tests/codegen_check_multi` | 多文件 codegen 断言（目录名=测试名，含 `f2c_check.txt`） |
| `MULTI_DIR` | `tests/e2e_multi` | 多文件 e2e |
| `UNIT_DIR` | `tests/unit` | pytest |
| `RUNTIME_DIR` | `tests/runtime` | C++ 探针（`.cpp`，ctest 判） |
| `SKILLS_DIR` | `.github/skills` | 各 skill 自己的 `tests/` |
| `GEN_DIR_TESTS` | `tests/e2e_gen` | 生成式测试 |
| `BLACKLIST_PATH` | `tests/blacklist.json` | 黑名单 |
| `CACHE_DIR` | `tests/cache` | 输出缓存 + 指纹 |
| `RESULTS_YAML` | `tests/cache/0_fingerprints.yaml` | PASS-only 指纹缓存 |

**`discover_tests()`**（`:266-305`）聚合六类：
1. `SINGLE_DIR` 与 `CODEGEN_CHECK_DIR` 下后缀属 `FORTRAN_EXTS` 的文件 → `entry.stem`
   （`:270-275`）；
2. `MULTI_DIR` 下**是目录且含 `CMakeLists.txt`** → `entry.name`（`:276-279`）；
3. `MULTI_CHECK_DIR` 下**是目录且含 `f2c_check.txt`** → `entry.name`（`:280-287`）；
4. `GEN_DIR_TESTS` 下**目录且同时含 `gen.py` 与 `check.py`** → `entry.name`（`:288-296`）；
5. `pytest_test_dirs()` 下 `test_*.py` 且非 `conftest.py` → `entry.stem`（`:297-301`）；
6. `RUNTIME_DIR/*.cpp` → `entry.stem`（`:302-304`）。
返回 `sorted(tests)`（`:305`）。

`FORTRAN_EXTS = ('.f', '.f90', '.F', '.F90', '.for', '.f77')`（`:31`）。

**多文件测试的源集合**：`find_sources(name)`（`:187-220`）返回**全部**源（用于指纹与新鲜度），
而 `find_source(name)`（`:166-184`）只返回第一个匹配。`find_sources` 对多文件目录做
`d.rglob(f'*{ext}')` 并去重排序（`:203-206`）；对生成式测试返回 `gen.py` 所在目录的全部 `.py`
（`:216-218`）。docstring（`:191-196`）解释为何必须全量：只指纹第一个源会漏掉参考可执行文件
编译的其它 `.f`。

**pytest 目录解析顺序**：`pytest_test_dirs()` = `[UNIT_DIR, *skill_test_dirs()]`
（`:231-238`）；`skill_test_dirs()` 取 `.github/skills/<skill>/tests/`（`:223-228`）。
`runtime_test_file` / `pytest_test_file` 是 discovery/classification/runner/指纹共用的
单访问器（`:241-263`）。

### 2.2 分类 `classify_test`（`:325-361`）

判定顺序（docstring `:328-337` 与代码一致）：
1. `pytest_test_file(name)` 命中 → `unit`
2. `runtime_test_file(name)` 命中 → `runtime`
3. `CODEGEN_CHECK_DIR/<name>.<ext>` 存在 → `codegen_check`（`:344-346`）
4. `MULTI_CHECK_DIR/<name>/f2c_check.txt` 存在 → `codegen_check`（`:347-348`）
5. `find_source(name)` 文本含 `CODEGEN_CHECK` → `codegen_check`（`:349-351`）
6. `GEN_DIR_TESTS/<name>/gen.py` 存在 → `e2e_gen`（`:352-354`）
7. `MULTI_DIR/<name>/CMakeLists.txt` 存在：CMakeLists 不含 `alforce_add_convert` → `custom`，
   否则 `e2e_multi`（`:355-360`）
8. 兜底 → `e2e_single`（`:361`）

`ALL_KINDS` 与 `PYTEST_KINDS`（`:309-322`）：`PYTEST_KINDS = (KIND_UNIT,)` 只含 unit；
runtime 明确**不**在内（注释 `:321-322`：它要编译并运行，需构建后端）。

### 2.3 4 种 FC×width 配置

`CONFIGS = [('gfortran', False), ('gfortran', True), ('ifort', False), ('ifort', True)]`
（`:123-124`）。但 `run_all` 里的实际枚举顺序是
`configs = [(f, i8) for i8 in int8_modes for f in fc_list]`，其中
`fc_list = ['ifort', 'gfortran']`、`int8_modes = [False, True]`
（`:1547-1550`）。因此四配置为 `(ifort,i4) (gfortran,i4) (ifort,i8) (gfortran,i8)`。

配置标签 `RunResult.config` = `f"{'i8' if int8 else 'i4'}_{self.fc}"`（`:136-138`）。

### 2.4 `run_config` 三相位（`:486-1099`）

这是 build-system 边界（CMake/Ninja/CTest 只此一处）。docstring（`:500-514`）描述：

- **Phase A — convert**：`ninja -k 0` 跑 `f2c_<t>_convert` 目标（`:701-780`）。先
  `cmake` configure（增量，缓存 + 指纹，见 §2.5）→ `_prune_gen_dirs`（`:648`）→ 取
  `ninja -t targets all` 过滤存在的目标（`:680-683`）→ 跑 convert targets（`:705-719`）→
  判定 `converted`（生成目录里是否有 `.cpp`/`.h`，`:730-732`）→ 失败者**串行重试一次**
  （`:736-746`）→ 仍失败记 `CONVERT_FAIL` 并清理该测试 `gen/<t>` 里的残留 `.cpp`/`.h`
  （`:747-771`）。
- **Phase B — 结果缓存**（`:781-817`）：对 `converted` 中每测试，除 `codegen_check` 外
  `_load_cached`（`:793`）；缓存命中直接产生 PASS。若 `to_build` 为空且无 fortran_ref/custom/
  runtime → 「all fresh」提前返回（`:804-811`）。**codegen_check 永不缓存**（`:781-792`，
  注释：其判定就是 CHECK 断言）。
- **Phase C — compile + run**（`:819-1097`）：拼目标列表（`:828-834`）→
  `_build_with_victim_requeue` 构建（`:864-866`）→ 按目标存在性判成功（`:897-917`）→
  `ctest -R` 跑可运行集（`:951-1024`）→ 组装结果（`:1033-1097`）。

**关键的“缺省即失败”原则**：ctest 判词无法解释 → `BUILD_FAIL`（`:1063-1068`）；codegen_check
无判词 → `BUILD_FAIL 'codegen-check CHECK did not run'`（`:1075-1082`）；runtime 无判词 →
`BUILD_FAIL`（`:1083-1087`）；否则 `BUILD_FAIL 'no artifact'`（`:1088-1089`）。

### 2.5 CMake configure 与指纹

- 构建目录：`build_test_v2_{i4|i8}_{fc_short}`（`_build_dir`，`:423-425`）。
- configure 命令（`:573-591`）：`cmake -G Ninja -S tests -B <dir>`，带
  `-DCMAKE_BUILD_TYPE`、`-DFC_COMPILER`、`-DCMAKE_Fortran_COMPILER`、`-DCMAKE_CXX_COMPILER`、
  `-DINT8`、`-DCMAKE_SUPPRESS_REGENERATION=ON`；int8 时加 `-DREAL8=ON`、`-DGFORTRAN_DP8=ON`。
- **配置指纹** `cfg_fp = '\x00'.join(cfg_cmd + _cmake_source_fp())`（`:610`），写入
  `<build_dir>/.cmake_config.fp`（`:612`）。`cache_ok` = 存在 `CMakeCache.txt` 且
  `build.ninja`（`:613-614`）。三态（`:615-641`）：指纹相同 → 跳过；cache 存在但无指纹文件 →
  信任 cache 并补写指纹；否则重跑 cmake。注释（`:625-631`）记录真实事故：
  `-fdefault-double-8` 被静默吞掉的 `gap_matmul_module_array_rhs`。
- `_cmake_source_fp()`（`:428-460`）对 `tests/*.txt`、`tests/cmake/*.cmake`、`tests/cmake/*.py`、
  `tests/e2e_gen/**/*.py` 的名字+内容做 sha256，进程内 memo（`:447-448`）。

### 2.6 缓存语义（`tests/cache/*.txt`）

Fortran 参考输出缓存路径：`txt_path` = `tests/cache/<name>_<fc_short>_{i4|i8}.txt`
（`:418-419`）。

- **只在 diff PASS 后写入**（由 `scripts_v2/util/f2c_diff.py:343-352` 写）。
- `_fortran_cache`（`:1375-1400`）：当 `.txt` 存在、有源文件、且 `.txt` mtime ≥ 所有源的最大
  mtime（`:1389-1392`）且内容不含 `_BAD_CACHE_PATTERNS` 时，跳过 Fortran 构建。
- `_BAD_CACHE_PATTERNS`（`:109-116`）＝ `Cannot open file` / `Fortran runtime error` /
  `forrtl:` / `severe (` / `Error termination` / `file not found`。
- `_prune_stale_fortran_cache`（`:1430-1460`）在 diff 前删除过期或中毒缓存。

**结果指纹缓存**（PASS-only，`tests/cache/0_fingerprints.yaml`）：
- `save_results`（`:1845-1885`）只写 PASS；非 PASS 项从 yaml 删除（`:1871-1875`）；指纹为
  `MISSING-ARTIFACTS` 的 PASS 也不写（`:1877-1881`）。
- `_cpp_set_fingerprint`（`:1707-1736`）＝ md5(全部源) + md5(生成产物集) + `_runtime_fp()` +
  `compiler_id()` + `_cmake_source_fp()[0]`；无生成产物时返回 `'MISSING-ARTIFACTS'`（永不匹配）。
- `_src_dependent_fingerprint`（`:1739-1755`）＝ md5(测试源) + `src/**/*.py` 与
  `src/runtime/*.h` 的最新 mtime。
- `_load_fingerprint`（`:1800-1820`）整份 yaml 每进程最多解析一次（path/mtime/size 判缓存）。

### 2.7 黑名单与并行

- `load_blacklist`（`:383-401`）：把 `common` 组合并进 `gfortran`/`ifort` 两组，同时保留
  `common` 键。
- `_resolve_jobs`（`:463-483`）：策略而非旋钮——恒返回 `max(1, os.cpu_count())`。
- `_run_configs`（`:1588-1634`）：≥2 配置用 `ProcessPoolExecutor`（每配置一进程），
  `jobs_per = max(1, n_cores // len(configs))`（`:1617`）；单配置直接串行。指纹缓存是模块级
  全局，进程池隔离（docstring `:1598-1604`）。
- 内存墙：`_MEM_BUDGET` 由 `/proc/meminfo` 的 `MemAvailable` 的 80% 除配置数推导
  （`_mem_budget_bytes`，`:1139-1158`），经 `systemd-run --user --scope -p MemoryMax=...`
  施加（`_mem_capped`，`:1175-1190`）；`_can_cgroup` 探测一次（`:1161-1172`）。

### 2.8 结果导出与聚合

- `RunStatus`（str Enum，`:82-96`）：`PASS/DIFF/TIMEOUT/BUILD_FAIL/CONVERT_FAIL/
  CPP_BUILD_FAIL/FORTRAN_BUILD_FAIL/SKIP/NOT_FOUND`。
- `cached_results()`（`:1823-1836`）：把 yaml 展开成全部 PASS 的 `RunResult` 列表（`report`
  子命令用）。
- `aggregate_failures`（`:1888-1909`）：按测试聚合，`fail_type` 取最坏状态（`FAIL_TYPE_RANK`，
  `:1897-1899`）。

---

## 3. `scripts_v2/test_perf.py` — 性能最小复现运行器

### 3.1 入口与 flag

`main()`（`scripts_v2/test_perf.py:204-255`），argparse（`:205-214`）：

| flag | 类型 | 默认 | 语义 |
|---|---|---|---|
| `--max-ratio` | float | `inf` | PASS 阈值 `cpp/fort`；`inf` = 只看不拦（`:206-209`） |
| `--runs` | int | 5 | 每二进制计时次数（`:210`） |
| `--pin` | int | `None` | `taskset -c N` 钉核（`:211-212`） |
| `filter` | 位置，可选 | `''` | 子串过滤 case 名（`:213`、`:223`） |

### 3.2 编译/计时参数

- `FFLAGS`（`:37-40`）= `-O2 -w -fno-range-check -fno-automatic -fcray-pointer
  -finit-local-zero -fallow-argument-mismatch -fallow-invalid-boz` 及一组 `-fno-tree-*`。
- `CXXFLAGS`（`:44-45`）= `-std=c++17 -O2 -fcf-protection=none -fno-strict-aliasing
  -fno-tree-loop-distribute-patterns -w`。注释（`:41-43`）云云 `-fno-tree-loop-distribute-patterns`
  阻止 g++ 把运行时长度的清零循环变成 memset。
- `PERF_DIR = ROOT/tests/perf`（`:33`）；`SRC_RUNTIME = ROOT/src`（`:34`）。

### 3.3 算法要点

- `_perf_available()`（`:56-60`）：`shutil.which('perf')` 探测一次（memo 于 `_PERF_OK`）。
- `run_wall(cmd,cwd)`（`:63-70`）：裸跑，失败返回 `None`。
- `run_cycles(cmd,cwd)`（`:73-94`）：`perf stat -e cycles:u -x ' '`，解析含 `cycles:u` 且首列
  数字的行（`:89-93`）。
- `run_abab(fort,cpp,cwd,pairs,pin)`（`:97-130`）：每对交替顺序（`:110`），分别取最小 wall 与
  最小 cycles，返回 `(fort_ms, cpp_ms, fort_cycles, cpp_cycles)`。
- `one_case`（`:133-201`）：gfortran 编译→`run_pipeline.py` 转换→g++ 编译→ABAB 计时（`:178-182`）；
  比值 `wall_ratio = cpp_t/fort_t`（`:188`），`cyc_ratio` 仅当两 cycle 都拿到（`:189-191`），
  判词比 `ratio = min(wall, cyc)`（`:193-194`），`verdict = 'PASS' if not gate or ratio <= limit`
  （`:195`）。
  失败判词：`FORT_BUILD_FAIL`/`CONVERT_FAIL`/`CPP_BUILD_FAIL`/`RUN_FAIL`
  （`:153`、`:167`、`:175`、`:184`）。

### 3.4 输出

表头 `case / fort_ms / cpp_ms / wall|cyc / verdict`（`:232-234`），尾行
`N cases, M FAIL (gate_note)`（`:254`），有 FAIL 则 `sys.exit(1)`（`:255`）。
注释云云「`C PERF_RATIO`/`C PERF_XFAIL` 头注释只是文档、无 per-case override」（docstring
`:14-16`）——代码未在任何处读取这些注释，**注释云云，代码未证实**。

---

## 4. `scripts_v2/tdd_loop.py` — TDD 修复循环入口

### 4.1 入口与 flag

`main()`（`scripts_v2/tdd_loop.py:36-92`）。flag（`:38-50`）：

| flag | 默认 | 语义 |
|---|---|---|
| `--agent` | `None` | agent profile 名（默认 config.json 第一个 profile）（`:38-39`） |
| `--max-iterations` | 100 | **全局**循环上限（防死循环，只限处理条目数）(`:40-42`) |
| `--entry` | `None` | 只处理指定条目（focus 模式）(`:43-45`) |
| `--commit ENTRY_ID` | `None` | 人工补录提交：校验报告契约 + done 后提交 src/（`:46-47`、`:52-53`） |
| `--reopen ENTRY_ID` | `None` | 把 skip 条目重开为 open（`:48-49`、`:54-62`） |

### 4.2 三条执行路径

1. **commit 模式**（`:52-53`）：`return commit_entry(args)`（`edd.tdd.commit_entry`）。
2. **reopen 模式**（`:54-62`）：`todo_v2.mark_reopen(PROJECT_ROOT/'todo_v2.yml', args.reopen)`，
   格式错 → `return 2`。
3. **修复循环**（`:64-91`）：构造 `FlowCtx(args, root, todo_path)`（`:64-65`）。若有 `--entry`，
   用**内联 focus flow**（`:71-86`）：`todo_parse` → `focus_loop`
   （cond = `tdd_mods.focus_still_open`，body = `todo_focus_entry → agent_tdd_task →
   check_report_contract → check_git_guard → branch(verify_kind: unit→unit_pytest /
   default→verify_regression) → verify_full_regression → commit_src`）。否则用
   `tdd_mods.tdd_flow(args)`（`:88`）。最后 `run_flow(ctx, flow)`，`ABORT` → 返回 1，否则 0
   （`:89-92`）。

### 4.3 TDD flow 本体（`edd/modules/tdd_mods.py:498-529`）

```
todo_parse
loop[entry_loop: cond=has_open_entry, max_iter=args.max_iterations]
  body:
    todo_next_entry
    agent_tdd_task
    check_report_contract
    check_git_guard
    branch(verify_kind): unit → [unit_pytest] / default → [verify_regression]
    verify_full_regression
    commit_src
    commit_gap_variant
```

循环唯一终止条件是 `has_open_entry`（`:82-90`，每次重读 todo_v2.yml，无快照）；`max_iterations`
只是死循环保险丝，非单条目尝试限额（docstring `:499-509`）。

### 4.4 关键判据

- `_dispatchable_open`（`:23-74`）跳过三类不可由 src/ 修复的条目：`FORTRAN_BUILD_FAIL`、
  每个剩余失败配置都在其编译器黑名单里的条目、测试已不存在的陈旧条目；`requirement` 也跳过
  （docstring `:26-45`，代码 `:59-73`）。
- `check_report_contract`（`:190-340`）：读 `tdd_log/<id>_report.json`；`fixed` 但空
  `files_changed` 视为 verify-only（`:207-212`）；`need_help` 会分派 repair-test-case skill
  （`:281-334`）。
- `check_git_guard`（`:343-411`）：`git_guard_check` 失败时只还原被改/删的 `tests/`（`:366-371`），
  保留新增未跟踪测试（供 `commit_gap_variant`）；硬失败（无 src/ 改动 / agent 自行提交）不再
  重试而是 EXIT（`:383-409`）。
- `verify_regression`（`:429-433`）→ `verify.verify_regression`；`verify_full_regression`
  （`:436-446`）→ 全量跑并把 todo 同步到位（判决由表的后置状态决定）。

### 4.5 flow 框架 `edd/mod.py`

- 信号：`NEXT='next'`、`ABORT='abort'`、`EXIT='exit'`、`RETRY='retry'`（`edd/mod.py:39-42`）。
- `FlowCtx`（`:46-57`）、`Mod`（`:59-66`）、`Loop`（`:62-68`）、`Branch`（`:71-76`）。
- `register`（`:82-91`）把 `def name(ctx)->signal` 注册进 `MODULES`。
- `run_flow`（`:111-123`）顺序执行；`_run_loop`（`:156-182`）`RETRY` 重启 body 不重查 cond，
  超 `max_iter` 打印警告、置 `ctx.loop_limit`、返回 `NEXT`（`:168-176`）。

---

## 5. `scripts_v2/archive_state.py` — 完整状态归档

### 5.1 入口与 flag

`main()`（`scripts_v2/archive_state.py:746-778`）。flag（`:747-763`）：

| flag | 类型 | 默认 | 语义 |
|---|---|---|---|
| `--label` | str | `''` | 归档目录名后缀（`:750`） |
| `--root` | Path | `None` | 归档另一个 checkout 的构建状态（`:751-752`） |
| `--no-sources` | store_true | | 只存二进制+META，跳过 tar（`:753-754`） |
| `--list` | store_true | | 打印计时索引（`:755`）→ `show_index()` |
| `--list-sources` | store_true | | 打印每归档所存内容（`:756-757`）→ `show_sources()` |
| `--rebuild-index` | store_true | | 从所有 META 重建 `index.tsv`（`:758-759`）→ `rebuild_index()` |
| `--prune N` | int | | 只保留最新 N 个归档（`:760-761`）→ `prune()` |
| `--prune-behind TAG` | str | `None` | 删除 strict-behind 该 tag 的归档（`:762-763`）→ `prune_behind()` |

无上述 flag 时执行 `archive(label, root, with_sources=not no_sources)`（`:777`）。

### 5.2 目录与产物

归档根 `benchmarks/history/<stamp>_<rev>[_label]/`（`HISTORY` `:76`，命名 `:478-481`）。
一次归档（`archive()` `:468-551`）产生：

| 产物 | 来源 | 代码 |
|---|---|---|
| `<id>_curr` / `<id>_origin` | 每个语料实例的产品（文件则复制，目录则 tar） | `_artifacts` `:128-158`；`:484-492` |
| `<id>_cpp_candidates.tar.zst` | `build_<proj>/cpp_candidates` | `_archive_sources` `:270-330`（`:287-299`） |
| `<id>_f2c_state.json` | `build_<proj>/f2c_state.json` | `:300-304` |
| `src.tar.zst` | 本 checkout 的 `src/` | `:312-326` |
| `uncommitted.diff` | `git diff HEAD`（脏树时） | `:519-521` |
| `untracked.txt` | 未跟踪路径列表 | `:522-525` |
| `META` | `json.dumps(meta, indent=2)` | `:526` |

`<id>` 是语料的 `binary_name`（docstring `:29-33`）。产品形状由**构建产物**决定：单可执行
`bin/<binary>` 或 `bin` 下目录（driver suite）；探测在输出上，不看名字（`_artifacts`
`:128-158`）。

### 5.3 `META` 字段（`archive()` 拼装 `:494-526`）

| 字段 | 内容 | 代码 |
|---|---|---|
| `revision` / `branch` / `dirty_worktree` | git 状态 | `_revision` `:179-189`；`:495-497` |
| `label` / `archived_at` | 标签与时间戳 | `:498-499` |
| `artifacts` / `missing` | 复制成功/缺失列表 | `:500-501` |
| `timings` | 门禁 CPU 时间与判词 | `_gate_timings` `:369-428` |
| `source_state` | src/ 摘要 + 未提交变更 | `_source_state` `:431-464` |
| `sha256` | 每产物 sha256；目录另加 `<art>:drivers` 内容摘要 | `:506`、`:511-513` |
| `sources` / `sources_archived` | 每项目生成树+stem 状态、src 的摘要 | `_archive_sources` `:328-329` |

### 5.4 `timings` 的读取（`_gate_timings` `:369-428`）

- 读 `<root>/regression_test.sh.log`（`:383`）。
- 判词：含 `✘` 或 `FAILED — aborting` → `FAIL`；`✔` 计数 ≥ 4 → `PASS`；否则 `UNKNOWN`
  （`:386-391`）。注释（`:373-378`）云云归档在收尾横幅前发生，故不能读横幅。
- 用 `re.split(r'^\s+TEST \d+ — .*$')` 切块（`:401`），`_match_log_block`（`:351-366`）按块内
  出现的 config 文件名或 tree_root 名归属语料。
- `origin`/`curr` 分别用正则抓 `benchmark OK — ([0-9.]+)s`（`:407-410`）；无 origin 时回退到
  `_persisted_reference`（`:411-418`，读 `origin_*_time.txt`）；ratio = curr/origin（`:423-427`）。

### 5.5 内容寻址

- `_dir_digest(base)`（`:193-209`）：对 `(相对路径, 内容)` 做 sha256（流式），返回
  `(hexdigest, 文件数)`；路径也入哈希，改命中也算变更。
- `_sha256_file`（`:212-217`）。
- `_tar_zst`（`:220-245`）：用 **GNU tar --zstd**（非 Python tarfile），`executables_only`
  时只收可执行文件（`:233-239`）。

### 5.6 索引与清理

- `index_header`（`:563-576`）：TSV 头，列随 checkout 描述的语料伸缩；列组为
  `dir/rev/branch/state/label` + 每语料 `{id}_sha/{id}_origin_s/{id}_curr_s/{id}_ratio` +
  `src_sha/gate/srcs`。
- `_index_row`（`:579-611`）：目录型语料用 `<id>_curr:drivers` 摘要优先（`:604-605`）。
- `show_index`（`:614-623`）、`show_sources`（`:626-649`）、`_all_meta`（`:652-662`）。
- `rebuild_index`（`:665-684`）：从每个 META 重写 `index.tsv`（META 是真相，索引是派生视图）。
- `prune(keep)`（`:687-693`）：保留最新 N 个。
- `prune_behind(tag)`（`:696-728`）：`git rev-parse --short tag` 求 tag 版本
  （`:705`）；对每目录用 `_rev_of_dir`（`:731-743`，优先 META.revision，否则目录名尾部 `_<rev>`）
  求其 rev，再用 `git merge-base --is-ancestor rev tag` 判断是否 strict-behind（`:715-717`），
  是则删除。

### 5.7 语料发现

`_corpora(root)`（`:87-95`）→ `edd.config.discover_configs`；`_corpus_instances`（`:98-125`）
为每语料解析 `curr_dir = tree/CURR_NAME` 与 `origin_dir = tree/<origin_instance>` 或
`tree/origin_<mode>`（`:117-124`）。`CURR_NAME`/`ORIGIN_PREFIX` 来自 `build_plan`
（`:84`）。

---

## 6. `scripts_v2/rebuild_from_archive.py` — 重建/检视归档版本

### 6.1 入口与 flag

`main()`（`scripts_v2/rebuild_from_archive.py:503-598`）。flag（`:504-550`）：

| flag | 类型 | 默认 | 语义 |
|---|---|---|---|
| `--rev` | str | | 版本（或唯一前缀）(`:507`) |
| `--archive` | str | | 直接给归档目录 (`:508`) |
| `--newest` | store_true | | 用最新归档 (`:509-510`) |
| `--project` | str | `None` | 按 `binary_name` 选语料；默认归档里唯一的语料 (`:511-514`) |
| `--mode` | `{release,debug,relwithdebinfo}` | `release` (`:515-516`) |
| `-j/--jobs` | int | `None` (`:517`) |
| `--scratch` | Path | `/tmp/f2c_rebuild` (`:518`) |
| `--extract-only`/`--materialize-only` | store_true（互斥组） | | 只解包校验不构建 (`:521-524`) |
| `--build-only` | store_true（互斥组） | | 构建已有 scratch，保留手改 (`:525-527`) |
| `--diff REV_A REV_B` | nargs=2（互斥组） | | 两归档生成树对比 (`:528-529`) |
| `--cat PATH` | str（互斥组） | | 直接打印归档内一个生成文件 (`:530-531`) |
| `--list` | store_true（互斥组） | | 列归档 (`:532`) |
| `--extra-fflags` | str | `''` | 追加 Fortran 选项（全局，含内嵌 BLAS 子项目）(`:534-538`) |
| `--extra-cxx-flags` | str | `''` | 追加生成 C++ TU 选项（语言守卫）(`:539-543`) |
| `--reset` | store_true | | 重解包，丢弃手改 (`:544-545`) |
| `--verify` | store_true | | 打印重建二进制与归档二进制的对比 (`:546-547`) |
| `--full` | store_true | | 配 `--diff` 写完整 unified diff (`:548-549`) |

### 6.2 三条强制规则（docstring `:27-34`）

1. **内容决定身份，而非版本**：归档由生成树与 `src/` 的摘要寻址；`materialize` 重解包后重算
   摘要比对（`:372-377` 校验生成树；`:338-341`、`:352-355` 校验 tar 的 sha256）。docstring 云云
   一个 dirty 树根本没有 revision（`:24-28` 与 `:27-34`），代码证实：`find_archive` 按目录名
   `*_<rev>*` 匹配（`:162`），META 校验才是身份判据。
2. **runtime include 来自构建脚本自身位置**：`BUILD_DRIVER` 是本 checkout 的
   `edd/generic_builder.py`（`:75`），构建时传 `--project-root plan['scratch']`（`:454`），
   否则会静默编译到错误 `src/`。
3. **`--cpp-candidates` 必须与 `--f2c-state` 同时给**：`build()` 同时传两者（`:455-456`）；
   docstring（`:28-31`）云云只给前者会走纯 Fortran 路径且无报错——这两条都在 `build()` 里，
   代码证实其**总是**成对传入。

### 6.3 子命令实现

- **`--list`**（`cmd_list` `:249-277`）：遍历 `HISTORY`，从 META.timings 取首个
  `<id>_curr_s` 的语料列（`:260-268`）。
- **`--cat PATH`**（`cmd_cat` `:185-196`）：`tar -xOf` 直接吐到 stdout，成员名
  `{cpp_candidates_member}/{relpath}`（`:191`）。
- **`--diff A B`**（`cmd_diff` `:210-246`）：各解包到临时目录，`diff -rq` 分类
  `differ/only_a/only_b`（`:223-232`）；`--full` 时 `diff -ru` 写到
  `benchmarks/diff_<A>_<B>.txt`（`:238-243`）。
- **`--extract-only`**：`materialize` 后直接返回（`:580-583`）。
- **`--build-only`**：读 scratch 的 `.rebuild-plan.json`（`<scratch>/.rebuild-plan.json`，`:294`），
  取项目（`--project` 或第一个）再走 `manual_diff` + `build`（`:560-592`）。

### 6.4 定位与物化

- `find_archive`（`:140-169`）：`--archive` 需有 META（`:151`）；`--newest` 取最新目录（`:154-159`）；
  `--rev` 按 `*_<rev>*` 匹配，多个则提示用最新（`:162-169`）。
- `materialize`（`:281-389`）：
  - 已有 scratch 且 `.rebuild-plan.json` 的 `archive` 相同 → 复用（这正是手改工作流的前提，
    `:294-300`）；不同归档 → 报错要 `--reset`（`:299-300`）。
  - 把每语料的 `corpus_root` 与 `overlay` 各源根**符号链接**到 scratch 的同 repo 相对路径
    （`:313-329`）。
  - 解 `src.tar.zst`（先校验 sha256，`:337-341`）与每语料 cpp_candidates tar（`:351-360`），
    校验 `f2c_state.json` sha（`:361-365`），并把解出的树与 META 里 `cpp_candidates_digest` 比对
    （`:372-377`）。
  - 写 plan（含每项目 `cpp_candidates`/`f2c_state`/`digest_archive`/`flags` 等，`:378-388`）。
- `manual_diff`（`:408-434`）：scratch 树摘要 ≠ 归档摘要时，重解包并 `diff -ru`，写
  `<scratch>/manual.diff`（`:432`）；摘要相同则早返回 `None`（`:420-421`，省一次重解包）。
- `build`（`:437-474`）：命令行
  `python -u edd/generic_builder.py -b <scratch>/build_<proj> --config <cfg> --mode <m>
  -j <n> --project-root <scratch> --f2c-state <...> --cpp-candidates <...> [--clean]`；
  `--extra-*` 用 `--flag=value` 拼（`:460-464`，注释：值以 `-` 开头，空格分隔会被 argparse
  误吞）。构建后校验 `build_dir/bin/<binary>` 存在（`:471-473`）。
- `verify`（`:476-501`）：打印归档二进制/重建二进制的字节数与 `.text`（`readelf -SW`），
  明确是信息而非 pass/fail 门（docstring `:479-484`：字节必不同，路径与时间戳入二进制）。

---

## 7. `scripts_v2/compile_facts.py` — 编译事实的唯一权威

### 7.1 数据结构

- `CompileFact`（frozen dataclass，`:62-100`）：`directory/command/file/output/flags/synthesized`。
  `flags` 由 `command` **派生**（docstring `:69-71`），`to_json` 只投影四标准字段（`:84-87`），
  `to_manifest`/`from_manifest` 是跨进程序列化（`:89-100`）。
- `command_for(fc, flags, source, output)`（`:103-133`）：把 flags 反拼成命令行（
  `-fdefault-integer-8`/`-fdefault-real-8`/`-fno-automatic`/`-finit-local-zero`/`-ffixed-form`
  /`-ffree-form`/`-I`），使「flag 描述的事实」有真实 command（docstring `:107-115`）。
- `CompileFacts`（`:136-223`）：`entries`（按绝对源路径）、`default`、`provenance`、
  `conflicts`、`globals`、`default_set`、`cc_disagreed`。
  `for_file`（`:163-168`）用 `_overlay`；`global_flags`（`:170-177`）；`to_compile_commands`
  （`:180-182`）；`to_manifest`/`from_manifest`（`:184-213`）；`log_lines`（`:215-220`）。

### 7.2 合并规则

- `_overlay(entry, default)`（`:226-250`）：`include_dirs` **相加**（`:238-240`）；`fixed_format`
  是唯一三态字段，仅当 `None` 才填（`:246-248`）。
- `_consensus(values)`（`:256-267`）：唯一值才返回 `(val, True)`，否则 `(None, False)`。
  注释（`:259-263`）以 LAPACK 的 3491@i4 / 3489@i8 说明。
- `facts_from_pipeline_args(argv)`（`:270-303`）：从 `pipeline_args` 读 `--int8/-i8`、
  `--real8/-r8`、`--fno-automatic`、`--finit-local-zero`、`--fc`、`--include-dir`。
  注释云云（`:278-282`）一个早期 bug 读了不存在的 `cfg['fno_automatic']`——代码证实本函数存在
  就是为了从另一拼写读取。

### 7.3 组装 `build_compile_facts`（`:306-410`）

优先级（docstring `:326-336`）：**编译数据库 > 命令行 > 内建默认**。所有 `Optional` 参数三态，
`None` = 调用者没说（`:320-325`）。
逐 `_SCALAR_FLAGS`（`:58-59`）解析（`:359-376`）：
- `cc_set[name]` 为真 → 用数据库值；命令行给了不同值则记 conflict（`:361-366`）。
- 该字段在 `cc_disagreed` 且命令行给了值 → 记 conflict 且全局留在内建默认（`:367-371`）。
- 命令行给了 → 用命令行（`:373-374`）；否则内建默认（`:375-376`）。
随后为每个源建 entry：数据库有记录则沿用，否则合成（带真实 command，`:388-402`）；
`globals = _derive_globals(entries, default)`（`:408`）。

### 7.4 数据库读取

- `_compilation_of(data)`（`:417-448`）：接受裸数组或协议对象（`compile_commands` 或旧拼写
  `compilation`）；协议须 `protocol_version == PROTOCOL_VERSION` 否则抛错（`:438-443`）。
- `_parse_via_format_parser`（`:451-470`）：把编译数组写临时文件后交给
  `src.compile_commands.parse_compile_commands`（统一 flag 词表）。
- `_tree_expand`（`:473-488`）：展开 `${TREE}`，未给 `tree_root` 时抛错。
- `_from_database`（`:491-534`）：**唯一**解析数据库处；产出 `entries`，并用
  `_consensus_default`（`:537-573`）求数据库级默认/分歧。
- `_derive_globals`（`:576-600`）：分歧时回落默认（`:592-595`）。

---

## 8. `scripts_v2/build_plan.py` — 语料计划解析

### 8.1 实例名与树

- `ORIGIN_PREFIX = 'origin_'`、`CURR_NAME = 'curr'`（`:32-33`）。
- `instance_tree(tree_root, instance, mode)`（`:36-68`）：`curr` → `base/curr`；`origin` 或
  `origin_*` → `base/<ORIGIN_PREFIX><mode>`；其它名字若该树存在则采纳，否则抛错（`:63-68`）。
- `capture_tree(cfg)`（`:71-96`）：`origin_instance` 是相对 `tree_root` 的路径；绝对或含 `..`
  则抛错（`:92-95`）。
- `protocol_tree(cfg)`（`:99-106`）：`${TREE}` 的语义 = `capture_tree` 或 `tree_root`。
- `roots_from_config(cfg)`（`:109-127`）：由语料**协议**（`roots_from_compile_commands`）回答。
- `own_sources(proto, sources)`（`:130-183`）：按协议 `own_roots` 收窄到语料自有单元；
  `own_roots` 空则返回全部（`:153-155`）；身份用协议 `stem`（`:164-177`）；收窄后为空则抛错
  （`:178-182`）。注释（`:158-163`）记录：把 `file`（绝对）当 stem 会拒掉 MYSTRAN 全部 3106 单元。

### 8.2 `resolve(cfg, project_dir)`（`:186-317`）

单一通道是语料**协议**（`:225-229`）；无 `protocol` 键抛错（`:226-229`）；协议文件不存在时尝试
读 `<protocol>.gz` 并展开（`:234-255`），否则抛错。流程：
- `tree_root = protocol_tree(cfg)`（`:260`）→ `parse_compile_commands`（`:261`）→
  `sources`（`:262`）→ `own_sources` 收窄（`:270-271`）→ `roots`（`:272`）。
- 调 `build_compile_facts(...)` 组装 `cfg['compile_facts']`（`:285-296`），并用
  `facts_from_pipeline_args(cfg.get('pipeline_args') or [])` 读 `pipeline_args` 里的事实
  （`:285`）。
- 写 `cfg['file_flags']`（`:297-298`）、`sources`（`:300`）、`tree_roots`（`:301`）、
  `source_to_dir`（`:302`）、`cc_roots`（`:273`）。
- `fc`：若 config 未声明且数据库有 command，取 `cmds[0].flags.compiler`（`:311-312`），
  最后 `setdefault('fc','gfortran')`（`:313`）。

`from_plan(cfg)`（`:320-336`）：缺失 `sources`/`source_to_dir` 则抛错（计划必须已解析）。
`flags_for(plan, source)`（`:339-342`）：取 `plan['file_flags']`，否则空 `FileCompileFlags`。

---

## 9. `scripts_v2/full_cpp_sweep.py` — 全 C++ 扫描

### 9.1 入口与 flag

`main()`（`scripts_v2/full_cpp_sweep.py:163-234`）。flag（`:164-184`）：

| flag | 默认 | 语义 |
|---|---|---|
| `--config`/`-c` | `f2c_nastran95.json` | 语料 config (`:166-167`) |
| `--all-pass` | store_true | 临时把每 stem 置 PASS，先备份 (`:168-169`) |
| `--build-dir` | `None` | 构建目录（默认 `<target>/curr`）(`:170-171`) |
| `--benchmark` | store_true | 构建成功后也跑 benchmark；非 PASS（DIFF/TIMEOUT/CRASHED）同样进修复流 (`:172-176`) |
| `--max-iterations` | 50 | 最大 build→fix 轮数 (`:177-178`) |
| `--agent` | `list_agent_names()[0]` | agent profile (`:179-181`) |
| `--mode`/`-m` | `debug` | 构建模式 (`:182-183`) |

`args.jobs = runner._resolve_jobs(None)`（恒全部逻辑核，`:187-189`）。

### 9.2 算法

- `_set_all_pass(ctx)`（`:61-71`）：备份到 `<target>/f2c_state.sweep_backup.json`
  （`BACKUP_SUFFIX` `:50`），再把每 stem 置 `STATE_PASS`。
- `_build_all_cpp(ctx, stem_status)`（`:74-85`）：`reconcile.ensure_current(ctx)` 后调
  `ctx.builder._build_mixed(...)`。
- `_build_and_maybe_benchmark`（`:88-120`）：构建失败 → `(False, out, STATE_BUILD)`；
  无 `--benchmark` 且成功 → 结束；否则跑 `bench.run_benchmark_suite`，按计数取
  `STATE_CRASHED`/`STATE_TIMEOUT`/`STATE_DIFF`（`:107-117`）。
- `_run_baseline_fix(ctx, output, fail_status)`（`:123-160`）：置 baseline 上下文
  （`ctx.baseline=True`、`ctx.key=st.BASELINE_KEY`、`ctx.stem='baseline'`），抽错误行
  （`:146-150`），`run_flow(ctx, fix_flow(ctx))`；关键点是**虚拟 baseline key 绝不写回
  `f2c_state.json`**（`:155-157`）。
- 主循环（`:210-233`）：每轮构建；成功打印并返回 0；失败则 `_run_baseline_fix`，`giveup` →
  返回 1；预算耗尽 → 返回 1。

---

## 10. `scripts_v2/protocol_variant.py` — 纯 C++ 协议推导

### 10.1 定位（docstring `:3-43`）

由**纯 Fortran 协议 + 部署事实**经**映射表**推导**纯 C++ 协议**；协议与状态表再经扁平生成器
产出一份构建。映射表以 `driver_pair` 为键，放 `scripts_v2/data/driver_map/`
（`_MAP_DIR` `:77`；`_PAIR_DIR` `:79`）。两类事实分开：**grammar**（表）与 **deployment**
（`Deployment`）。

### 10.2 对象命名规则

`OBJECT_RULES`（`:65-75`）：`source_name` → `'{source_name}.o'`；`stem` → `'{stem}.o'`。
`object_path_for(cpp_source, cfg)`（`:349-376`）应用声明规则，并**镜像源在 `cpp_root` 下的
路径**（`:369-376`）。注释（`:357-367`）记录 LAPACK 十个同基名 `aladhd_64.f` 造成 96 个对象冲突。

### 10.3 驱动表加载

- `_drivers()`（`:84-97`）：读 `drivers/*.json`，按 `name` 与 `aliases` 建索引，memo 于 `_CACHE`。
- `driver_family(driver)`（`:100-119`）：按 basename 查；未知名回退到「最长的已声明前缀匹配」
  （`:113-116`），仍无则抛 `ProtocolError`。
- `available_maps()`（`:122-135`）：读 `pairs/*.json`，返回 `'<from>-><to>'`。
- `cpp_driver(pair)`（`:138-147`）：目标驱动名（供扁平生成器链接转换产物时使用）。
- `_pair(pair)`（`:150-199`）：`keep` 来自 **target** 驱动，`drop` 来自 **source** 驱动；
  `defines`/`cpp_std`/`runtime_flags` 来自 target；`driver` = target 名字（`:179-192`）；
  pair 文件可覆盖 `cpp_std`/`runtime_flags`/`defines`（`:195-197`）。

### 10.4 `Deployment`（`:202-295`）

字段：`tree`、`cpp_root`、`runtime_include`、`corpus_root`、`object_rule`、`obj_dir`、
`policy_flags`、`optimize`、`extra_includes`、`capture_tree`、`protocol_path`。
`__post_init__`（`:252-270`）校验 `object_rule` 已知、`cpp_root` 必填且须绝对/`${TREE}` 锚定、
`runtime_include` 必填。`placement_roots()`（`:272-295`）：有 protocol+capture_tree 时用
`_protocol_roots`（`:287-289`），否则回落 `tree`/`corpus_root`。

### 10.5 命令改写

- `cpp_flags_for(fortran_command, cfg, table)`（`:314-344`）：**顺序即语义**，后写覆盖前写；
  语料 policy 在前、强制集在后（`:326-343`）。
- `_split_flags(argv, table, optimize)`（`:501-570`）：`drop` 先于 `keep`；`module_dir` 连操作数
  一起丢（`:530-537`）；`value_flags` 保留两元素（`:542-545`）；`structural_pair` 跳两步
  （`:546-548`）；`structural_single`/非 flag 跳一步（`:549-551`）；`optimized` 的级别丢弃
  （`:559-562`）；`drop` 前缀命中丢，`keep` 前缀命中留，否则丢并报告（`:563-568`）。
- `_defines_of`（`:573-590`）、`_macro_name`（`:593-600`）、`_macro_ops`（`:603-628`）、
  `_merge_defines`（`:631-648`）。
- `_rewrite_command`（`:651-682`）：重建为 `[table['to'], *kept, *cpp_flags_for(...), '-c',
  cpp_source, '-o', cpp_output]`（`:680-681`）。

### 10.6 源放置

- `_abs_source`（`:396-418`）：文件相对 `directory`；`${TREE}` 按传入 `tree` 展开。
- `converted_source_for`（`:441-477`）：**委托**给 `src.output_layout.assign_dirs`
  （`:465`、`:473`）——注释（`:449-458`）记录 MYSTRAN 3106 单元曾整体错位一至三层。
- `in_tree_space`（`:480-496`）：把路径重新拼回 `${TREE}` 空间（`:489-495`）。

### 10.7 主变换

- `to_cpp(proto, pair, cfg)`（`:685-765`）：非 fortran 语言条目原样带过（`:700-705`）；否则
  算 `cpp_source`/`cpp_output`、改写命令、`replace(entry, ..., language='cpp', provides=(),
  uses=(), preprocess='')`（`:715-733`）；products 只改 `output`/`libs`/`driver`
  （`:735-743`）；generated_inputs 逐元素重拼 `${TREE}`（`:749-757`）。
- `merge_variants(fortran, cpp)`（`:768-798`）：把两形态合成一份供扁平生成器消费；**products/
  generated_inputs/own_roots/tests/support_files 取自 fortran**（`:789-797`）。注释
  （`:782-787`）记录 `own_roots`/`tests` 曾被落下导致范围与测试注册双双静默出错。

---

## 11. `scripts_v2/run_pipeline.py` — 管线入口

21 行（`:1-21`）。把仓库根（`realpath` 解析，兼容符号链接调用）插进 `sys.path`（`:14-16`），
`from src.pipeline import main`（`:18`），`__main__` 调 `main()`（`:20-21`）。
注释（`:11-13`、`:3-7`）云云「避免每个文件各自 `sys.path.insert`（架构审计 H-2）」，
代码证实只有 sys.path 设置与转发两个动作。

---

## 12. `scripts_v2/util/` 各模块

### 12.1 `util/f2c_diff.py` — 差异比较器（CTest 调用）

**职责**：跑 Fortran 参考与 C++ 产物，逐字符比较 stdout，返回 0（匹配）/1（不匹配）。

**flag**（`main` argparse `scripts_v2/util/f2c_diff.py:266-277`）：

| flag | 默认 | 语义 |
|---|---|---|
| `--name` | 必填 | 测试名 (`:268`) |
| `--fc` | `gfortran` | Fortran 编译器短名 (`:269`) |
| `--build-dir` | `_DEFAULT_BUILD_DIR` | 构建目录 (`:270-271`) |
| `--int8` | store_true | INTEGER 8 字节 (`:272`) |
| `--expect-exit` | int，`None` | 覆盖源里声明的退出码 (`:273-276`) |

**可执行路径**：`gen/<name>/f2c_<name>_cpp` 与 `gen/<name>/f2c_<name>_<fc>`
（`resolve_cpp_exe`/`resolve_fort_exe` `:48-52`）。

**退出码契约**（docstring `:8-10`）：0 = 匹配，1 = 不匹配。代码证实：`sys.exit(0)` 于
`:353`、`sys.exit(1)` 于 `:377`；另有 Fortran/C++ 运行失败时 `sys.exit(1)`（`:306`、`:315`、
`:319`、`:324`）。

**`run_exe`（`:103-164`）的退出码语义**（docstring `:104-126`，代码证实）：
- `returncode < 0`（信号死亡）→ 一定失败（`:140-144`）。
- 期望值比较（`:155`）：`expect == 0` 时判 `returncode != 0`；否则判 `returncode == 0`——
  即非零期望只比较「零/非零」。
- 超时 → `(False, "TIMEOUT")`（`:161-162`）。
- stderr **不**入记录（`:136-139` 只收集用于 detail）。

**`F2C_EXPECT_EXIT`**（`:233-264`）：正则 `F2C_EXPECT_EXIT\s+(\d+)`（`:238`）从
`tests/e2e_single`/`e2e_multi` 中同 stem 的文件读期望码（`:245-264`）；有 `--expect-exit` 时
命令行优先（`:246-247`）。

**缓存**（`_cache_txt_path` `:206-215`）：`tests/cache/<name>_<fc><_i8|_i4>.txt`。
`_cache_looks_bad`（`:229-231`）用 `_BAD_CACHE_PATTERNS`（`:220-227`）判中毒。**只在 PASS
后写缓存**（`:343-352`）。若缓存命中却不匹配，回退到**现跑参考**再比一次（`:328-341`）。

**比较算法**：委托 `alcorpora.verify.compare.lockstep` / `normalize`（`:185`、`:188-200`）；
`compare_outputs(gen, base, rtol=0.05)` 调 `lockstep(..., max_diffs=20)`（`:199`）。
即真正的比较原语在外部包 ALCorpora 里。`save_diff`（`:64-101`）在不匹配时写
`gen/<name>/<name>_diff.txt` 并复制两侧可执行文件。

### 12.2 `util/check_pass_metadata.py` — Pass 元数据一致性

**做什么**：用 AST 检查每个 Pass 类的 `produces` 声明与其实际 `ctx.X` 写入一致（docstring
`:2-39`）。双向：
- 写了 `ctx.X` 但 `produces` 未声明 → missing（`:287-290`）；
- `produces` 声明了但类体从未引用 → spurious（`:292-295`）。

**实现要点**：`_CtxCollector`（`:113-238`）识别直接写入、别名写入（`x = ctx.X` 后 `x[k]=`，
`:146-159`、`:160-170`）、以及跨 pass helper 调用（`visit_Call` 跟随导入符号，`:225-238`）。
`_PIPELINE_OWNED = {"parse_result"}` 由流水线基础设施写，排除（`:50`、`:284`）。
`_find_pass_classes`（`:253-272`）只收基类含 `Pass` 的类。

**flag**：`--verbose`（`:301`）。**退出码**：0 一致，1 有差异，2 错误（docstring `:38`，
代码 `:315-322` 返回 0/1；2 未出现，`待确认`）。

### 12.3 `util/agent_runner.py` — 通用 Agent 接口

**配置来源**：`config.json` 的 `agent` 数组（`_CONFIG_PATH` `:36`）；per-agent 环境来自
`.vscode/agent.json`（`_AGENT_CONFIG_PATH` `:35`，`_load_agent_env` `:94-108`，key 形如
`<profile>_env`）。

**API**：`load_agent_config(name, config_path)`（`:39-68`）返回 `{"name","args"}`，配置缺失/无效
回落到默认 profile；`list_agent_names`（`:71-91`）；`run_agent(prompt, *, agent, args, env, cwd,
continue_session, log_path, timeout, **kwargs)`（`:216-277`）。

**占位符**：`_build_command`（`:203-213`）替换 `{prompt}`，并把 `{continue}` 换成 `--continue`
或删除空参数。

**超时/进程组**：`_stream_process`（`:111-151`）用 `select` 逐行读，超时则 `_kill_group`
（`:154-176`，SIGTERM→SIGKILL 整个进程组）并返回 124（`:137`）。`_spawn` 用
`start_new_session=True` 建独立进程组（`:199`）。

**CLI**：`python3 agent_runner.py <prompt> [--agent NAME]`（`:280-288`）。

### 12.4 `util/check_type_checking_runtime.py` — TYPE_CHECKING 运行期使用检查

**做什么**（docstring `:2-27`）：找出**只在 `if TYPE_CHECKING:` 里导入、却在运行期使用**的名字
（mypy 看不见，pytest 也常看不见）。作用域是真词法作用域（类体不进入其方法的可见集，
`:20-22`）。注释（`:7-11`）记录 `src/lowering/expr_hir.py` 的一次真实事故。

**flag/入口**：无 flag；参数为路径，默认 `git diff --name-only HEAD` 的 `.py`
（`:197-202`）。只解析 `.py`（`:211-212`）；语法错单独打印不计数（`:219-224`）。
**退出码**：0 干净，1 有命中（`:238-243`）。

### 12.5 `util/check_determinism.py` — 输出确定性

**做什么**（docstring `:2-18`）：在 `PYTHONHASHSEED ∈ (0,1,2)`（`SEEDS` `:31`）下跑同一
`run_pipeline.py`，逐字节比较输出。`run_pipeline`（`:34-46`）设 env 并调管线；
`normalize_report`（`:54-74`）剥掉 report JSON 的 `timestamp`；`collect_files`（`:77-82`）排除
`__pycache__`；`compare_dirs`（`:97-109`）收集差异。

**flag**：`--config`/`-c`、`--single`、`--target-dir`、`--out-dir`、`--keep-temps`、
`--jobs`/`-j`（`:114-119`）。**退出码**：0 确定，1 有差异，2 管线报错（`:149-169`）。

### 12.6 `util/audit_hotspots.py` — 审计热点排序（建议性）

**做什么**（docstring `:2-27`）：按**实测修复密度**排序审计队列
`score = fixes*2 + touches`（`:124`）。`_radon_blocks`（`:71-87`）取 radon 复杂度 ≥ 阈值；
`_history`（`:90-112`）用 `git log -S<name> -- <path>`（按文件作用域）与 `--grep=^fix` 统计。
`_tool`（`:41-54`）优先 `.venv/bin`。

**flag**：`-n/--limit`（20）、`--min-complexity`（21）、`--root`（`src`）、`--json`
（`:134-139`）。**退出码恒 0**（docstring `:26-27`、代码 `:143-160`）——它是审计输入，非门禁。

### 12.7 `util/f2c_check.py` — codegen CHECK 断言

**做什么**（docstring `:2-43`）：对声明 `CODEGEN_CHECK` 的测试，把源里 `CHECK:` 注释断言与生成
的 `.cpp`/`.h` 匹配。语法 `CHECK[QUALS]: NOT|HAS <pattern>`（正则 `:99`）。
`KNOWN_QUALS = {I4, I8, GFORTRAN, IFORT}`（`:51`）；`_applies`（`:54-64`）按 `int8`/`fc` 过滤；
未知限定符是 ERROR（`:105-110`）。

**flag**（`:68-88`）：`--name`、`--src`（`extend`，可重复）、`--multi`（对任意深度所有
`.cpp`/`.h` 匹配）、`--build-dir`、`--int8`、`--fc`。**退出码**：0 成功，1 失败（`:141-153`）。

### 12.8 `util/check_width_threading.py` — 宽度参数化不变量

**做什么**（docstring `:2-17`）：静态检查两类宽度相关错误：
1. 读了 `int_width`/`real_width` 但未绑定 → `check_unbound`（`:42-67`）；
2. 调宽度参数化 helper 时漏传宽度 → `check_calls`（`:108-126`）；
另加 `ctx` 未绑定的镜像检查 `check_ctx_uses`（`:70-105`）。
`WIDTHS = ("int_width","real_width")`（`:25`）；被调方签名末两位恰为两宽度才算 threaded
（`:115`）。

**flag**：`--quiet`（`:130`）。**退出码**：任一失败 → 1（`:147`）。

### 12.9 `util/git_utils.py` — git/repo 状态共享层

**做什么**（docstring `:2-12`）：工作流脚本的**唯一** git 调用点。函数：
`git`（`:20-23`）、`git_config_user_name`（`:26-28`）、`git_head`（`:31-33`）、
`git_is_ancestor`（`:36-44`）、`git_log_authors`（`:47-50`）、`git_status`（`:55-88`，解析 porcelain，
`--untracked-files=all`）、`git_dirty`/`git_is_clean`（`:91-99`）、`git_diff_names`（`:104-119`）、
`git_checkout`（`:124-126`）、`git_reset_soft`/`git_reset_mixed`（`:129-142`）、`git_add`（`:147-150`）、
`git_commit`（`:153-166`，可 `-c user.name=` 覆盖作者）、`snapshot_mtimes`（`:171-177`）、
`newest_mtime`/`oldest_mtime`（`:180-189`）。
约定（docstring `:8-12`，代码证实）：显式 `cwd`；列表函数返回 `[]`；commit 返回 `(rc, output)`。
`newest_mtime` 被 runner 的 `_src_dependent_fingerprint` 使用（runner `:29`、`:1753-1754`）。

### 12.10 `util/sort_f2c_state.py` — 排序 f2c_state

按状态优先级排序 `stem_status`（`STATUS_ORDER` `:16-24`：
`BUILD_FAIL<CRASHED<DIFF<TIMEOUT<SLOW<TODO<PASS`），再按名。用法
`python3 sort_f2c_state.py <f2c_state.json> [-o out]`（`:33-55`）。无 `stem_status` 键 → 退出 1
（`:46-48`）。注意：AGENTS.md 云云 `f2c_state.json` 只由 `edd_loop.py` 写；本工具会**直接重写**
输入文件（`:53-54`）——是人工维护辅助，非 edd 循环的一部分。

### 12.11 `util/verify_behavior.py` — 强制证据门

**做什么**（docstring `:2-18`）：手工跑单测试并输出地面真相。把参数转成
`test.py run <test> -j 4 -v`（`:56-60`），解析「`[ i/n] STATUS test [config]`」行（`:65-73`）。
**退出码**：0 PASS，1 DIFF，2 FAIL（BUILD_FAIL/FAIL/TIMEOUT），3 NOT_FOUND（`:75-95`）。
第一行输出 `PASS|DIFF|FAIL|NOT_FOUND`（docstring `:15-17`，代码 `:78-95`）。

### 12.12 `util/check_no_scratch_debris.py` — 临时产物检查

**做什么**（docstring `:2-43`）：拒绝被当作项目内容的临时产物。只标**永远非法**的形状：
`out/_out/ref` 目录（`BAD_DIRS` `:55`）、构建扩展名（`BAD_SUFFIXES` `:58`）、仓库根的 Fortran
源（`FORTRAN_SUFFIXES` `:60`）、仓库根的未跟踪 ELF（`_is_elf` `:72-77`）。
`find_debris`（`:80-105`）默认用 git 未跟踪列表（`:63-69`）。
**退出码**：0 干净，1 有产物（`:108-122`）。

### 12.13 `util/verify_gap.sh` — 最小复现验证脚本

Bash（`:1-50`）。流程：gfortran 编译运行（`:16-21`）→ `run_pipeline.py` 转换（`:23-26`）→ g++
编译（`:30-35`）→ 链接+运行（`:37-41`）→ `diff` 两输出（`:43-50`）。
**退出码**：0 DIFF=0、1 有 DIFF 或构建失败、2 Fortran 不合法、3 转换失败。
这是**中间诊断**脚本，不构成回归门（AGENTS.md 硬规则：回归只走 `test.py`）。

---

## 13. `scripts_v2/data/driver_map/` 的作用

驱动映射表的**唯一消费者**是 `protocol_variant.py`（`_MAP_DIR`/`_DRIVER_DIR`/`_PAIR_DIR`
`:77-79`）。结构：

```
data/driver_map/
  drivers/<name>.json   — 单个编译器驱动的 flag 词汇（source 侧或 target 侧）
  pairs/<from>-<to>.json — 一对驱动的覆盖项
```

**`drivers/*.json`**（已读全部）：
- `gfortran.json`：SOURCE 侧，含 `drop`（Fortran 专有）、`structural_pair`、`structural_single`、
  `value_flags`、`module_dir`、`defines`（`-DF2C_COMPILER_GFORTRAN` 等）。
- `g++.json`：TARGET 侧，含 `keep`、`cpp_std`（`-std=c++17`）、`runtime_flags`
  （`-fno-strict-aliasing`）。
- `ifort.json`：SOURCE 侧，`drop`（`-assume`、`-integer-size` 等），`defines`
  （`-DF2C_COMPILER_IFORT`、`-DF2C_ABI_IFORT`）。
- `clang++.json`、`icpc.json`：TARGET 侧。
`driver_family` 按 `name`/`aliases` 解析（protocol_variant.py `:84-119`）。

**`pairs/*.json`**：`gfortran-g++`、`gfortran-clang++`、`gfortran-icpc`、`ifort-g++`、
`ifort-clang++`、`ifort-icpc`，各含 `from`/`to`/`cpp_std`/`defines`。
`available_maps()` 从目录读出 6 对（`:122-135`）。

---

## 14. `scripts_v2/util/corpus_setup/` — 语料获取与手工事实

### 14.1 `setup_mystran.py`（189 行）

从 GitHub 下载 MYSTRAN 源码与 4 个子模块（`SOURCES`/`SUBMODULE_URLS` `:23-35`），并调用
`_materialize_generated_headers()`（`:70-140`）在**源码树**里生成 MYSTRAN 的 CMake 配置期头
（`superlu_config.h`、`Binaries/METIS/include/metis.h`）。`setup()`（`:143-186`）在每次运行时都
调 `_materialize_generated_headers()`（`:180-184`，注释：树存在 ≠ 树完整）。
`PROJECT_ROOT = parents[3]`（`:19`）。`__main__` 返回 0/1（`:189-190`）。

### 14.2 `setup_nastran95.py`（182 行）

下载 NASTRAN-95 develop 分支（`TARBALL_URL` `:21`），并 `_apply_linux_patches()`（`:35-140`）打
三处补丁：`mds/btstrp.f` 的运行期 OS 检测、`bin/nastran.nml` 的路径分隔符、`dmap/rf/NASINFO`
的 `TIM = 16`（可复现性）。补丁**幂等**：先判 `new in text` 再判 `old in text`（`:124-135`，注释
记录不幂等会导致重复追加）。`setup()`（`:143-178`）在树已存在时**仍打补丁**（`:150-151`）。

### 14.3 `setup_lapack.py`（104 行）

下载 Reference-LAPACK（**钉在** `v3.12.0`，`:29`），失败回退 `git clone --depth 1`（`:65-77`）。
幂等（`:81-83`）。`PROJECT_ROOT = parents[3]`（`:22`）。

### 14.4 `facts_*.json`（手工事实）

`facts_mystran.json`、`facts_lapack.json`、`facts_nastran95.json` 是**人工编目的语料事实**
（产物后缀、比较 volatile 行、字段模型、重启链、prepare 环境等）。注释云云它们由
PDD 的 onboard 采集消费（`facts_nastran95.json._comment` 提到 `scripts_v2/onboard/extract.py`）；
**本仓库内 grep 未找到任何 Python 消费者，且 `scripts_v2/onboard/` 目录不存在**——这是
「注释云云，代码未证实」的一处；`待确认`其实际消费路径（可能在 ALCorpora 子模块）。

---

## 15. 交叉耦合速查

| 生产者 | 消费者 | 接口/产物 |
|---|---|---|
| `test.py run` | `edd/runner.run_all` → CMake/Ninja/CTest | `RunResult` 列表 |
| `edd/runner.save_results` | `tests/cache/0_fingerprints.yaml` | PASS-only 指纹 |
| CTest → `util/f2c_diff.py` | runner 的 DIFF 判词 | 退出码 0/1；写 `tests/cache/*.txt` |
| `test.py run` | `edd/verify.sync_todo_v2_incremental` | `todo_v2.yml` |
| `tdd_loop.py` | `edd/mod.run_flow` + `tdd_mods` | flow 信号 |
| `archive_state.py` | `benchmarks/history/*/META` + `index.tsv` | 归档 |
| `rebuild_from_archive.py` | `edd/generic_builder.py` + `META` | scratch 构建 |
| `build_plan.resolve` | `compile_facts.build_compile_facts` | `cfg['compile_facts']` |
| `protocol_variant.to_cpp` | `data/driver_map/{drivers,pairs}` | 纯 C++ 协议 |
| `full_cpp_sweep.py` | `edd/reconcile`、error-to-test flow | 全 C++ 构建 |

---

## 16. 待确认 / 注释未证实的点

1. `test_perf.py` 的 `C PERF_RATIO`/`C PERF_XFAIL` 头注释：代码未读取（docstring `:14-16`
   自称只是文档）。
2. `check_pass_metadata.py` 退出码 2 的触发路径：docstring `:38` 声称存在，代码未见返回 2。
3. `util/corpus_setup/facts_*.json` 的消费者：注释指向 `scripts_v2/onboard/extract.py`，
   但该文件/目录在本仓库不存在。
4. `edd/runner.py` 的 `RunResult.aggregate_failures` 等是否被 `test.py` 直接使用：
   `test.py` 通过 `verify.sync_todo_v2_incremental` 间接使用，未直接调用。
