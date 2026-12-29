# EDD 编排与构建侧 — 逐行设计文档

> **目标读者：完全不了解本项目的 agent。**
>
> 本文只讲 **EDD（Error-Driven Development）的编排与构建侧**，即下面这 11 个模块：
> `config.py` / `context.py` / `decision.py` / `flip.py` / `reconcile.py` /
> `dependency.py` / `verify.py` / `build.py` / `generic_builder.py` /
> `builder_seam.py` / `agent.py` / `f2c.py`。
>
> **纪律**：每条论断以**代码本身**为依据并附 `相对路径:行号`。docstring/注释只用来
> 定位，**不作为事实依据**；只能靠注释支撑的结论显式标注
> 「注释云云，代码未证实」。凡无法从代码确定处标注 `待确认`。
>
> 编译内核（`.f → .cpp` 的 16-pass branch-aware 管线，`src/`）不在本文范围；本仓其它章：
> [`edd-loop.md`](edd-loop.md)（循环引擎与状态机）、[`tools.md`](tools.md)
> （工具脚本）、[`../pdd/admission.md`](../pdd/admission.md)（语料准入/协议生成）。

---

## 0. 总览与 Temporal / SQLite 控制面架构（L3）

当前 EDD 编排运行在 **Temporal 持久化工作流 + `.alforce/state.db` (SQLite WAL) 唯一状态权威** 之上（`scripts_v2/orch/` 与 `scripts_v2/edd/`），通过 `continue_as_new` 保持数千 stem 语料的历史有界，并严格隔离读写面（`projection.py` 只读、`watch.py` 纯展示、`monitor.py` 与 `mcp_server.py` 暴露 15 个 Supervisor 工具）：

```mermaid
flowchart TB
    CLI["CLI 入口\nscripts_v2/alforce_cli.py / orch/cli.py\n(run / stop / abort / status)"]

    subgraph TEMP["Temporal 工作流层级 (scripts_v2/orch/ · 沙箱确定性)"]
        EDD["EddWorkflow (16-unit)\nedd_workflow.py\nPreflight -> Baseline -> 逐 stem 推进\ncontinue_as_new 有界历史"]
        BISECT["BisectWorkflow (10-unit)\nbisect_workflow.py\n二分批次定位坏 stem\ncontinue_as_new"]
        FIX["FixWorkflow (10-unit 子工作流)\nfix_workflow.py\nError-to-Test Agent -> 校验 FAIL\n-> 提交 tests/gap_* -> Reconvert"]
        TDD["TddWorkflow (7-unit 子工作流)\ntdd_workflow.py\nAgent 修 src/ -> 4 配置回归\n-> CodeReview -> commit src/"]
        EDD -->|"可选二分批次"| BISECT
        EDD -->|"stem 失败触发"| FIX
        BISECT -->|"定位坏 stem"| FIX
        FIX -->|"注册 todo_v2 后拉起"| TDD
    end

    subgraph ACT["Activities 与构建执行层 (scripts_v2/edd/)"]
        EXEC["edd_activities / bisect_activities / fix_activities / tdd_activities\nreconcile.py -> f2c.py -> generic_builder.py + flip.py -> verify/suite.py"]
    end

    DB[(".alforce/state.db\nSQLite WAL 唯一状态权威\nunits / events / stems / todo / alerts / issues")]

    subgraph OBS["只读投影、巡检与 Supervisor 控制面"]
        PROJ["edd/projection.py (严格只读)"]
        WATCH["edd/watch.py (Textual 纯展示看板)"]
        MON["edd/monitor.py (定时巡检写 alerts)"]
        MCP["edd/mcp_server.py (Supervisor MCP · 15 Tools)\nget_health / get_alerts / get_workflow_status\nget_agent_trace / stop_workflow / abort_workflow"]
        PROJ --> WATCH
    end

    CLI -->|"Signal: request_stop / abort\nQuery: status"| TEMP
    CLI -->|"status --json"| PROJ
    TEMP -->|"调度细粒度 Activity"| ACT
    ACT -->|"写入运行单元 / 事件 / 状态"| DB
    DB --> PROJ
    MON <-->|"巡检状态 / 写入告警"| DB
    MCP <-->|"读取证据 / 操作告警与议题"| DB
    MCP -.->|"stop_workflow / abort_workflow"| TEMP
```

### 0.1 一句话职责表

| 模块 | 行数 | 一句话职责 |
|---|---|---|
| `scripts_v2/edd/config.py` | 255 | 读 `config.json` / `f2c_*.json`，解析路径，装载 EDD 调参，跑 `setup_script` |
| `scripts_v2/edd/context.py` | 163 | 一次 EDD 运行的共享可变状态（路径、config、状态表、自增计数） |
| `scripts_v2/edd/decision.py` | 144 | 纯函数判定：选下一个 stem、把 build/bench 结果判成状态、标记不可转的 producer |
| `scripts_v2/edd/flip.py` | 221 | 把「协议 + 状态表」折成「这份构建编译哪些单元、各是什么形态」 |
| `scripts_v2/edd/reconcile.py` | 144 | `cpp_candidates` 的存在性/新鲜度检查与重建触发 |
| `scripts_v2/edd/dependency.py` | 385 | MODULE/USE 依赖图：层划分、拓扑序、producer 就绪判据 |
| `scripts_v2/edd/verify.py` | 245 | `tests/` 套件的验收（gap 必须 FAIL、修复必须全 4 配置 PASS、todo_v2 同步） |
| `scripts_v2/edd/build.py` | 168 | 一次「混合构建 + benchmark」的编排，返回 `(ok, output, fail_details, elapsed)` |
| `scripts_v2/edd/generic_builder.py` | 756 | 任意语料的构建器：协议 → 扁平 CMake → 编译/链接命令 |
| `scripts_v2/edd/builder_seam.py` | 135 | 构建器接缝：config → 唯一的 `GenericBuilder` |
| `scripts_v2/edd/agent.py` | 60 | 外部 agent 调用的统一封装（prompt/label/timeout/日志） |
| `scripts_v2/edd/f2c.py` | 192 | 转译器调用封装：扫源 → 生成状态 → 跑管线 → 整理产物 → 标 F2C_FAIL |

### 0.2 编排与构建侧模块依赖方向

```mermaid
flowchart TB
    CFG["edd/config.py\nload_config() / Tuning.load()"]
    PLAN["scripts_v2/build_plan.py\n解析 protocol -> sources / compile_facts"]
    CTX["edd/context.py\nEddContext (cfg, args, stem_status)"]
    SEAM["edd/builder_seam.py -> edd/generic_builder.py\nlayout_from_config -> GenericBuilder"]
    REC["edd/reconcile.py -> edd/f2c.py\nensure_current() -> convert_project.run_pipeline"]
    BLD["edd/build.py\nbuild_and_bench()"]
    FLIP["edd/flip.py + alcorpora/flat_cmake.py\nselect() / reconcile_state() -> 扁平 CMakeLists.txt"]
    BENCH["alcorpora/verify/reference.py\nrun_benchmark_suite() -> verify/suite.py"]
    DEC["edd/decision.py\nselect_next_stem() / classify()"]
    DEP["edd/dependency.py\nbuild_index() <- parse.json (MODULE/USE 拓扑)"]
    VER["edd/verify.py -> edd/runner.py\ntests/ 4 配置回归与 todo_v2 同步"]

    CFG --> PLAN --> CTX
    CFG --> CTX
    CTX --> SEAM
    CTX --> REC
    CTX --> BLD
    BLD --> SEAM
    SEAM --> FLIP
    BLD --> BENCH
    BENCH --> DEC
    REC -.->|"parse.json"| DEP
    DEP --> DEC
    CTX --> VER
```

关键事实：**语料验收（verification_plan）的解析与执行不在 `verify.py`**，而在
`build.py:133` → `alcorpora/verify/reference.py:170` → `suite.py`。`verify.py` 只管
`tests/` 目录那套回归套件（`runner.run_all`）。详见 §7 与 §12.6。

### 0.3 一条 EDD 迭代的调用链（源码级）

```
config.load_config(f2c_<corpus>.json, resolve_plan_now=False)   config.py:65
   └─ (稍后) ensure_plan(ctx)                                   config.py:134
EddContext(cfg, args)                                           context.py:25
   ├─ Tuning.load()                                             config.py:41
   └─ builder_seam.builder_for(...)                             builder_seam.py:120
         └─ GenericBuilder(layout_from_config(...))             generic_builder.py:275

每轮：
  decision.select_next_stem / advance_next                     decision.py:33 / 72
  reconcile.ensure_current(ctx)                                reconcile.py:30
  build.build_and_bench(ctx)                                   build.py:67
       ├─ builder._build_mixed(...)                            generic_builder.py:488
       │     └─ _generate → flat_cmake(...)                    generic_builder.py:390
       └─ bench.run_benchmark_suite(...)                       build.py:133
  decision.classify(build_ok, fail_details, bc)                 decision.py:45
  ctx.save()                                                   context.py:88
```

---

## 1. `scripts_v2/edd/config.py` — 配置装载、EDD 调参、外部脚本

### 1.1 模块常量

| 常量 | 值 | 行号 |
|---|---|---|
| `PROJECT_ROOT` | `Path(__file__).resolve().parents[2]`（即仓库根；`scripts_v2/edd/config.py` → 上溯 3 级） | `config.py:24` |
| `RETRY_RESET_STATES_DEFAULT` | `('WIP','BUILD_FAIL','CRASHED','DIFF','SLOW','TIMEOUT')` | `config.py:27-28` |
| `FIX_TRIGGER_STATES_DEFAULT` | `('BUILD_FAIL','CRASHED','DIFF','SLOW','TIMEOUT')` | `config.py:29` |
| `BUILDER_CONTRACT` | `('BINARY_NAME','_get_flags','_setup_build_dir','_build_fort','_build_mixed','_regenerate_makefiles','_stem_compiled_as_cpp')` | `config.py:213-215` |

`BUILDER_CONTRACT` 不再是「校验清单」也不是「回退加载器」——三个 per-corpus builder
模块已删除，它现在只是 `GenericBuilder` 导出的**名字清单**，供测试锚定唯一签名
（注释见 `config.py:203-215`；代码证实的是：这个元组在 `config.py` 内无任何读取点）。

### 1.2 `Tuning` — EDD 调参（根 `config.json` 的 `edd` 段）

```python
@dataclass
class Tuning:                                  # config.py:32-38
    retry_reset_states: tuple = RETRY_RESET_STATES_DEFAULT
    fix_trigger_states: tuple = FIX_TRIGGER_STATES_DEFAULT
    max_fix_attempts: int = 2
    max_verify_retries: int = 3
```

| 方法 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `Tuning.load` | `() -> Tuning` | 读 `<PROJECT_ROOT>/config.json` 的 `edd` 段；逐键回退默认 | `config.py:40-61` |

`load()` 的精确行为（`config.py:41-61`）：

1. 文件不存在或 JSON 非法 → 返回全默认 `cls()`（`42-45`）。
2. `edd` 不是 dict → 返回默认（`47-49`）。
3. `retry_reset_states` / `fix_trigger_states`：仅当是 list/tuple **且非空**才覆盖
   （`50-55`）。
4. `max_fix_attempts` / `max_verify_retries`：仅当 `isinstance(v, int)`、
   **不是 bool**、且 `v > 0` 才覆盖（`56-60`）。

**注意**：读的是**仓库根** `config.json`（`config.py:43`），不是语料的
`f2c_<name>.json`。两者的键空间完全不同（见 §1.6 / §1.7）。

### 1.3 `load_config` — 语料 config 的装载与路径解析

| 方法 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `load_config` | `(config_path: Path, *, resolve_plan_now: bool = True) -> dict` | 读语料 JSON、解析相对路径、可选地解析 plan | `config.py:65-131` |
| `ensure_plan` | `(ctx) -> None` | 幂等：plan 未解析则解析 | `config.py:134-145` |
| `discover_configs` | `(root: Path | None = None) -> list[dict]` | 扫 `f2c_*.json` | `config.py:148-189` |
| `resolve_script` | `(path_str: str, cfg: dict) -> Path` | 相对 config 目录解析脚本路径 | `config.py:193-198` |
| `run_setup_if_needed` | `(cfg: dict) -> None` | 跑 `setup_script` | `config.py:218-255` |

`load_config` 的步骤（逐行）：

| 步骤 | 代码 | 行号 |
|---|---|---|
| 文件不存在 → `log.action(ERROR)` + `sys.exit(1)` | | `80-82` |
| JSON 非法 → `sys.exit(1)` | | `83-88` |
| 记录 `cfg['_config_dir'] = config_path.resolve().parent` | | `89` |
| `target_dir` 存在则 resolve，否则 = `_config_dir` | | `91-94` |
| 定义局部 `resolve(p)`：相对则 `_config_dir / p` | | `96-97` |
| `include_dirs` 逐个 resolve | | `98` |
| `protocol` resolve | | `103-104` |
| `tree_root` / `runtime_include` resolve（**`cpp_root` 明确不在内**） | | `112-114` |
| `pipeline_args` / `module_dirs` 默认 `[]` | | `122-123` |
| `resolve_plan_now=False` → 直接返回 | | `124-125` |
| 否则 `scripts_v2.build_plan.resolve(cfg)` | | `130-131` |

**关键设计点（代码可证）**：

- **`fc` 不在此处给默认值**（`config.py:115-121` 的注释；代码证实：`setdefault` 只列了
  `pipeline_args` / `module_dirs` 两个键，`fc` 不在其中）。`fc` 的答案来自
  `build_plan.resolve`：它从协议/数据库读出编译器的 `fc` 字段后
  `cfg.setdefault('fc','gfortran')`（`build_plan.py:311-313`）。
- **`cpp_root` 不在这里 resolve**，因为它以 `${TREE}` 锚定，前缀 config 目录会破坏占位符
  （`config.py:108-110` 注释 + `112-114` 的键列表未含 `cpp_root`，两条一致）。
- **部署事实 vs 协议数据的边界**（这是本节要回答的核心问题）：
  - **协议数据**（机器无关，写在协议里）：单元、它们的编译命令、产物链接命令、
    模块提供/使用、生成的源、测试登记。见 `build_plan.py:9-16`。
  - **部署事实**（协议装不下、随机器/检出而变）：`target_dir`、`setup_script`、
    `fc`、`pipeline_args`、`include_dirs`、`tree_root`、`cpp_root`、
    `runtime_include`、`driver_pair`、`policy_flags`、`optimize`、`overlay`、
    `object_rule`、`mode_flags`/`flags`、`binary_name`、`corpus_root`、
    `extra_includes`、`cmake_generator`（后几项由
    `builder_seam.layout_from_config` 读取，见 §9）。

### 1.4 `ensure_plan` — 延迟解析（幂等）

```python
def ensure_plan(ctx) -> None:          # config.py:134
    if 'sources' in ctx.cfg:           # 142
        return
    from scripts_v2.build_plan import resolve as resolve_plan
    resolve_plan(ctx.cfg)              # 145
```

判据是 `'sources' in ctx.cfg`——`build_plan.resolve` 会把 `sources` 等键写进 `cfg`
（`build_plan.py:300-303`），所以第二次调用是 no-op。**为什么需要延迟**：语料的协议
本身可能是一个**构建产物**（`edd_loop.py:86-88` 注释：LAPACK 的 plan 来自一个只在
stream 的 reference build 跑完后才出现的文件），所以 front end 先用
`resolve_plan_now=False` 装载，等输入存在了再 `ensure_plan`。

### 1.5 `discover_configs` / `resolve_script` / `run_setup_if_needed`

- `discover_configs`：`sorted(base.glob('f2c_*.json'))`（`config.py:170`）；每个文件
  尝试 `json.loads`，失败或不是 dict 或缺 `tree_root` → 跳过（`171-176`）；返回
  `{'path','stem','id','binary_name','tree_root','protocol'}`，其中 `id` 取
  `binary_name`，缺则取 `path.stem`（`180-188`）。`tree_root`/`protocol` 相对化到
  config 目录（`185-187`）。
- `resolve_script`：绝对路径原样返回，否则 `cfg['_config_dir'] / p`（`193-198`）。
- `run_setup_if_needed`：`setup_script` 缺省直接返回（`235-237`）；脚本不存在 →
  `WARNING` 并返回（`239-242`）；否则 `subprocess.run([sys.executable, script_path],
  cwd=PROJECT_ROOT, capture_output=True)`（`245-246`），stdout 逐行回显，非 0 退出 →
  `ERROR` + `sys.exit(1)`（`250-254`）。**注意：即便语料根已存在也不跳过**——setup
  脚本同时负责「让树可用」（补丁/生成头文件），不只是下载（注释 `config.py:219-233`；
  代码证实的是没有 `if corpus_root.exists(): return` 之类分支）。

### 1.6 根 `config.json` 的全部键

根 `config.json`（`<repo>/configs/config.json`）有三个顶层键：`prompt`、`edd`、
`agent`。

#### `prompt` — agent 提示模板（键 → list[str]）

| 键 | 消费点 | 占位符 |
|---|---|---|
| `tdd` | tdd flow（`tdd_mods`） | `{first_todo}`、`{entry_id}` |
| `error_to_test` | `fix.et_task_prompt`（`fix.py:40-43`） | `{stem}`、`{subdir}`、`{fail_summary}`、`{src_file}`、`{build_log}` |
| `error_to_test_baseline` | `fix.et_task_prompt(baseline=True)` | `{fail_summary}`、`{build_log}` |
| `commit_fix` | commit-fix 步骤 | `{stem}`、`{paths}`、`{author}` |
| `commit_gap` | commit-gap 步骤 | `{stem}`、`{paths}`、`{description}`、`{author}` |

模板装载：`fix._load_prompt(key, root)`（`fix.py:21-26`）读 `cfg['prompt'][key]`，
是 list 就 join，否则包成单元素 list；`et_task_prompt` 用
`'\n'.join(...).format(**kwargs)`（`fix.py:43`）填词。

> 模板正文里出现的 `{{...}}`（如报告契约的 JSON schema）是 `str.format` 的转义花括号，
> 与占位符机制无关。`commit_fix` / `commit_gap` / `tdd` 的填词不在本文范围（属
> `edd-loop.md`）。

#### `edd` — EDD 调参

| 键 | 类型 | 本仓库当前值 | 语义 / 消费者 |
|---|---|---|---|
| `retry_reset_states` | list[str] | `["WIP","BUILD_FAIL","CRASHED","DIFF","SLOW","TIMEOUT"]` | `Tuning.retry_reset_states`（`config.py:50-52`）；被 `state.reset_retry` 用（`state.py:137-142`） |
| `fix_trigger_states` | list[str] | `["BUILD_FAIL","CRASHED","DIFF","SLOW","TIMEOUT"]` | `Tuning.fix_trigger_states`（`config.py:53-55`） |
| `max_fix_attempts` | int>0 | `100` | `Tuning.max_fix_attempts`（`config.py:56-60`） |
| `max_verify_retries` | int>0 | `3` | `Tuning.max_verify_retries`（`config.py:56-60`） |
| `agent_timeout_min` | int | `120` | `agent._agent_timeout_min`（`agent.py:20-30`）；`0`/缺省 → 无超时 |

#### `agent` — 外部 agent profile 数组

每个 profile：`{"name": str, "args": [str, ...]}`，`args[0]` 是可执行文件，
`{prompt}` 占位，`{continue}` 可选。本仓库 5 个 profile：`reasonix`、`opencode`、
`copilot`、`claude`、`codex`（`agent_runner.load_agent_config`，`agent_runner.py:39-68`）。

`--agent` 解析：各 CLI 入口用 `list_agent_names()` 作为 `choices`、取
`choices[0]` 作默认：

| 入口 | 行号 |
|---|---|
| `scripts_v2/edd_loop.py` | `edd_loop.py:64-66` |
| `scripts_v2/find_bad_apples.py` | `find_bad_apples.py:57` |
| `scripts_v2/full_cpp_sweep.py` | `full_cpp_sweep.py:180` |
| `scripts_v2/tdd_loop.py` | `tdd_loop.py:38`（默认 `None`，由 `load_agent_config` 回退到第一个 profile） |

`fix._run_tdd` 把 `ctx.args.agent` 透传给 `tdd_loop.py --agent`（`fix.py:77-78`）。

`list_agent_names()` 的兜底：文件缺失/非法/无具名 profile → `['opencode']`
（`agent_runner.py:71-91`）。`load_agent_config` 找不到名字时**回退到第一个
profile**，而不是报错（`agent_runner.py:64-68`）。

### 1.7 语料 `f2c_<name>.json` 的全部键（供对照）

三个随仓语料（`f2c_mystran.json` / `f2c_nastran95.json` / `f2c_lapack.json`）实际出现的键：

| 键 | 谁读 | 含义 |
|---|---|---|
| `comment` | 无人读（仅文档） | 说明这是「ALForce 如何消费语料」，不重述构建 |
| `tree_root` | `config.py:112-114`、`build_plan.protocol_tree` | 流拥有的**基根**；`curr` / `origin_<mode>` 在其下 |
| `protocol` | `config.py:103-104`、`build_plan.resolve` | 语料私有协议路径；`str` 或 `{'fortran':..,'cpp':..}` |
| `binary_name` | `layout_from_config`（`builder_seam.py:113`） | 单产物语料的可执行名 |
| `driver_pair` | `builder_seam.py:101` | 形如 `gfortran->g++`，是 driver_map 的**键** |
| `object_rule` | `builder_seam.py:111` | `source_name`（CMake）或 `stem`（NASTRAN-95） |
| `cpp_root` | `builder_seam.py:97` | 转换产物根，`${TREE}` 锚定 |
| `runtime_include` | `builder_seam.py:56-59` | 含 `runtime/` 的目录（= 仓库 `src/`） |
| `policy_flags` | `builder_seam.py:104` | 转换单元必带的**语料策略** flag（见 §8.7） |
| `include_dirs` | `config.py:98`、`build_plan.resolve:295` | 额外头文件目录 |
| `fc` | `convert_project.run_pipeline` | Fortran 编译器 |
| `target_dir` | `config.py:91-94` | 构建基目录 |
| `pipeline_args` | `config.py:122`、`build_plan.py:285` | 直接追加到 run_pipeline 命令 |
| `origin_instance` | `context.py:52-54` | 协议 `${TREE}` 解析到的**捕获树**名（`build_plan.capture_tree`） |
| `optimize` | `builder_seam.py:110`（仅 LAPACK） | 源优化级 → 转换后级别映射（`{"-O2":"-O3"}`） |
| `comments` | 无人读（仅文档） | 逐键人类说明 |
| `module_dirs` | `context.py:37` | Fortran `.mod` 输出目录（相对 `build_curr`） |
| `setup_script` | `config.py:235` | 见 §1.5 |
| `mode_flags` / `flags` | `builder_seam.py:76-81` | 每 mode 的 `(fflags,cxxflags)`；本仓库三语料**均未声明** |
| `extra_includes` | `builder_seam.py:103` | 额外 include |
| `corpus_root` | `builder_seam.py:99` | 源在构建树之外时的语料源根 |
| `extra_fflags` | `builder_seam.py:114`，**在 `_build_fort` 中被忽略**（见 §8.5） | 给 origin 构建的额外 Fortran flag |
| `cmake_generator` | `builder_seam.py:115` | 默认 `Ninja` |
| `overlay` | `builder_seam.py:116` | `(from,to)` 对，拷进新构建树 |

---

## 2. `scripts_v2/edd/context.py` — 一次运行的共享状态

### 2.1 `EddContext.__init__` 逐字段

`context.py:25-85`。构造签名 `(self, cfg: dict, args)`。

| 字段 | 值 / 表达式 | 行号 |
|---|---|---|
| `self.cfg` | `cfg` | `26` |
| `self.args` | `args` | `27` |
| `self.target_dir` | `cfg['target_dir']` | `30` |
| `self.cpp_candidates` | `target_dir / 'cpp_candidates'` | `31` |
| `self.build_curr` | `target_dir / 'curr'` | `32` |
| `self.build_latest` | `target_dir / 'latest'` | `33` |
| `self.log_dir` | `target_dir / 'f2c_log'` | `34` |
| `self.state_path` | `target_dir / st.STATE_FILE`（= `f2c_state.json`，`state.py:66`） | `35` |
| `self.module_dirs` | `[Path(p) for p in cfg.get('module_dirs', [])]` | `37` |
| `mode`（局部） | `getattr(args, 'mode', 'debug')` | `38` |
| `self.origin_dir` | 声明了 `origin_instance` → `instance_tree(target_dir, declared, mode)`；否则 `target_dir / f'origin_{mode}'` | `52-54` |
| `self.tuning` | `config.Tuning.load()` | `61` |
| `self.builder` | `builder_seam.builder_for(cfg, target_dir=Path(target_dir), args=args)` | `62-63` |
| `self.fflags, self.cxxflags` | `self.builder._get_flags(args.mode)` | `64` |
| `self.strategy` | `getattr(args, 'strategy', 'overwrite')` | `67` |
| `self.incr` | `strategy in ('overwrite','rotate')` | `68` |
| `self.use_latest` | `strategy == 'rotate'` | `69` |
| `self.keep_going` | `getattr(args, 'keep_going', False)` | `70` |
| `self.fix` | `getattr(args, 'fix', False)` | `71` |
| `self.advance` | `getattr(args, 'advance', None)` | `72` |
| `self.stem_status` | `{}`（`{stem_key: StemState}`） | `75` |
| `self.fix_attempts` | `{}` | `76` |
| `self.n_processed` | `0` | `77` |
| `self.deps` | `None`（稍后由 `dependency.build_index` 填） | `79` |
| `self.dep_order` | `None` | `80` |
| `self.stem_line_counts` | `{}`（stem → 源代码行数；供 `dependency.layered_groups` 排序） | `85` |

**注意两个不一致点（代码可证）**：

1. `mode` 用 `getattr(args,'mode','debug')` 取（`38`），但 `_get_flags` 直接用
   `args.mode`（`64`）。一个**没有** `mode` 属性的 `args` 会在 `64` 抛 `AttributeError`
   ——`getattr` 的默认值救不了第二处。
2. `self.fflags/self.cxxflags` 是从 `_get_flags` 拿的 mode flag，但它们在
   `generic_builder._build_fort` / `_build_mixed` 里**被完全忽略**（见 §8.5、§8.8）。

### 2.2 方法

| 方法 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `save` | `() -> None` | `st.save_state(self.state_path, self.stem_status)` | `88-89` |
| `is_baseline` | `() -> bool` | 无 WIP → True（即「没有进行中的 stem」） | `91-92` |
| `stats_line` | `() -> str` | 委托 `count.StemStats.from_status(...).line()` | `94-96` |
| `pass_wip_set` | `() -> set[str]` | `{s | v ∈ (PASS, WIP)}`——**这就是「这一版编译成 C++ 的 stem 集合」** | `98-100` |
| `purge_build_test_dirs` | `() -> None` | 只清**过期**的 `build_test_v2_*` | `102-121` |
| `clean_log_dir` | `() -> None` | 删 `f2c_log/` | `123-126` |

模块级：`_newest_src_mtime()`（`129-146`，`src/**` 最新 mtime，无 `src/` 返回 None）、
`_dir_mtime(path)`（`149-163`，目录下最新子文件 mtime）。

`purge_build_test_dirs` 的判据：`_dir_mtime(bd) > newest_src` 则保留（视为新鲜、可供
ninja/CMake 增量复用），否则 `shutil.rmtree`（`context.py:114-121`）。

---

## 3. `scripts_v2/edd/decision.py` — 判定块（纯函数）

### 3.1 函数清单

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `_eligible_key` | `(stem_status, dep_order, deps, include_wip, allow_fallback) -> str｜None` | 依赖感知的选 stem 内核 | `13-30` |
| `select_next_stem` | `(stem_status, dep_order=None, deps=None) -> str｜None` | TODO/WIP 优先，BUILD_FAIL 兜底 | `33-42` |
| `classify` | `(build_ok: bool, fail_details: str, bc) -> str` | build/bench 结果 → 状态名 | `45-54` |
| `_parse_error_tag` | `(fail_details: str, bc) -> str` | 失败行 → 规范状态名 | `57-69` |
| `advance_next` | `(stem_status, build_curr, dep_order=None, deps=None) -> str｜None` | 首个就绪 TODO 置 WIP 并删其目标文件 | `72-81` |
| `_remove_stem_objects` | `(build_curr, key) -> None` | 按**名字**在树里找该 stem 的目标文件并删 | `84-102` |
| `unconvertible_producers` | `(stem_status, deps) -> list[str]` | 把永不可转的 producer 标 `F2C_FAIL` | `105-144` |

### 3.2 `classify` — 判据来源

```python
def classify(build_ok: bool, fail_details: str, bc) -> str:   # decision.py:45
    if not build_ok:
        return st.STATE_BUILD                                # 51  → 'BUILD_FAIL'
    if fail_details:
        return _parse_error_tag(fail_details, bc)            # 53
    return st.STATE_PASS                                     # 54
```

**判据来源是 `fail_details` 字符串本身**，不是 `verification_plan` 的字段。
`fail_details` 由 `build.build_and_bench` 从 benchmark 输出里抽取
（`build.py:138` → `reference.extract_fail_details`，`reference.py:215-222`：
收集以 `CRASHED`/`TIMEOUT`/`SLOW`/`FAIL ` 开头的行，用 `'; '` 连接；一行都没有但
`bench_ok=False` → 常量 `'DIFF (unknown)'`）。

`_parse_error_tag` 的映射（`decision.py:57-69`）：

| 输入特征 | 输出状态 |
|---|---|
| `'TIMEOUT'` 出现在整串里（子串搜索） | `TIMEOUT` |
| 第一条（`split(';')[0].strip()`）的首词（去尾 `:`）以 `CRASHED` 开头 | `CRASHED` |
| 首词以 `FAIL` 开头 | `DIFF` |
| 首词 ∈ (`DIFF`,`TIMEOUT`,`SLOW`) | 原样 |
| 其他 | `DIFF`（兜底） |

**事实**：`bc`（`BenchCounts`）在 `classify` 与 `_parse_error_tag` 里**均未被引用**
（`decision.py:45-69` 全函数体）。也就是说计数对象不参与判定，判定只看
`fail_details` 文本。

### 3.3 `_eligible_key` / `select_next_stem` / `advance_next`

`_eligible_key`（`13-30`）：
- 遍历序：`dep_order` 若给则用它，否则 `stem_status` 的键序（`16`）。
- `F2C_FAIL` 的 stem 永不自动重试（`20-21`）。
- `TODO`（或 `include_wip` 且 `WIP`）且（`deps is None` 或 `producer_ready`）→ 立即返回
  （`23-26`）。
- `allow_fallback` 时，`BUILD_FAIL` 且 producer 就绪 → 记为兜底候选（`27-29`）。
- 返回兜底候选或 `None`。

`select_next_stem` = `_eligible_key(include_wip=True, allow_fallback=True)`（`41-42`）。
`advance_next` = `_eligible_key(include_wip=False, allow_fallback=False)`，命中则
置 WIP 并 `_remove_stem_objects`（`75-81`）。

`_remove_stem_objects`（`84-102`）：候选名字 =
`set(_stem_object_names(key)) | {f'{canonical_stem(Path(key).name)}.o'}`，然后在
`build_curr.rglob(name)` 上逐个 unlink。它按**名字**找，不按语料目录布局拼路径。

### 3.4 `unconvertible_producers` — 三种「没人读」的状态

`decision.py:105-144`。对每个 `status == TODO` 且 `deps.is_producer(key)` 的 stem：

1. 取 `consumers`；空 → 跳过（`130-132`）。
2. 任一 consumer 状态为 `None`（未记录）→ 跳过（`133-135`）。
3. **并非所有** consumer 都是 terminal（`StemState(s).is_terminal()`，即 PASS 或某种
   失败）→ 跳过（`136-139`）。
4. 所有 consumer 都 PASS → 跳过（producer 是 READY，不是 dead）（`140-141`）。
5. 否则标 `F2C_FAIL` 并记入返回列表（`142-143`）。

`is_terminal` 的定义见 `state.py:38-40`：`is_pass() or is_fail()`，
`ALL_FAILS` 见 `state.py:46-47`。

---

## 4. `scripts_v2/edd/flip.py` — 形态选择（哪些单元编译成 C++）

### 4.1 常量与函数清单

| 名称 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `CONVERTED_STATES` | `('PASS','WIP')` | **唯一**的「已转换」定义 | `flip.py:26` |
| `ClosureWarning` | `class(UserWarning)` | 状态被降级时的告警类型 | `29-30` |
| `variants_of` | `(protocol) -> dict[stem, dict[lang, CompileEntry]]` | 一个 stem 的两种形态 | `33-38` |
| `_tail_key` | `(text) -> str` | 比较形式：basename、去扩展、小写 | `41-48` |
| `_state_for_stems` | `(state, by_stem) -> dict` | 把状态表键（可能是尾巴）映射到**每个**同名 stem | `51-68` |
| `object_name_for` | `(stem, language) -> str` | `f'{stem}.cpp.o'` / `f'{stem}.f.o'` | `71-78` |
| `Reconciled` | dataclass | `state` / `demoted` / `messages` | `81-87` |
| `reconcile_state` | `(protocol, state, *, default='fortran') -> Reconciled` | 把不可达的转换降级 | `90-134` |
| `Selection` | dataclass | `entries` / `missing`；`as_protocol(source)` | `137-154` |
| `select` | `(protocol, state, *, default='fortran') -> Selection` | 每个 stem 选一种形态 | `157-192` |
| `closure_violations` | `(protocol, state) -> list[str]` | 报「Fortran 单元的模块由已转换单元提供」 | `195-221` |

### 4.2 精确操作（回答「某 stem 从 Fortran 换成 C++ 改哪些文件」）

**flip 不改任何文件**。它把「`protocol`（两种形态的单元表）+ `state`（状态表）」
折成一个 **单形态协议**（`Selection.entries`），然后由 `generic_builder._generate`
把它写成**一份 `CMakeLists.txt`**（见 §8.4）。所以一次 flip 的物理后果是：

1. 状态表里该 stem 的值变成 `PASS`（或 `WIP`）——写入 `f2c_state.json`
   （`context.save` → `state.save_state`，`state.py:121-128`）。
2. `_generate` 用 `flip.select` 选出 `cpp` 形态，`flat_cmake` 把该单元的
   `add_custom_command` 从「跑 Fortran 编译命令」换成「跑派生出的 C++ 编译命令」。
3. **对象文件名不同**：`object_name_for` 明确让两种形态**不共用名字**
   （`isamax.f.o` vs `isamax.cpp.o`，`flip.py:71-78`）——共用名会让 flip 每次重建，
   并让另一形态的陈旧对象顶账（注释 `flip.py:73-76`；代码证实后缀不同）。

**`select` 的选择规则**（`flip.py:157-192`）：

```
by_stem      = variants_of(protocol)                 # 169
from_state   = _state_for_stems(state, by_stem)      # 170
for stem, forms in by_stem.items():
    named = stem in from_state                       # 175
    want  = 'cpp' if from_state.get(stem) in CONVERTED_STATES else default   # 176
    entry = forms.get(want)
    if entry is None:
        if not named and len(forms) == 1:            # 状态没点名 + 只有一种形态
            chosen.append(单一形态)                    # 179-181
            continue
        ... 记 missing，选另一种形态                    # 182-190
        if 另一种也没有: raise ProtocolError           # 184-185
```

要点：
- 状态表「没点名」不是转换请求——单形态 stem 保持原形态（`177-181`）。
- 状态表「点了名但协议里没有该形态」→ **如实报告**（`Selection.missing`），取另一形态，
  不静默（`183-189`）。
- `state.py` 的状态值是 `StemState` 或等价字符串；`_state_for_stems` 按
  `_tail_key` 匹配，一个尾巴可对应**多个** stem（如两个产物各有一个 `lsame`），
  所以索引是 `{tail: [stem,...]}`（`flip.py:51-68`）。

### 4.3 `reconcile_state` — 分层规则与不动点

Fortran 的 `USE` 需要生产者产出的 `.mod`；转换后的单元**不产 `.mod`**
（`protocol_variant.to_cpp` 把 `provides=()`，`protocol_variant.py:725`）。因此：
「消费者还是 Fortran」⇒「生产者必须还是 Fortran」。

`reconcile_state`（`flip.py:90-134`）：
1. 建 `provider: {module → stem}`（`105-109`）。
2. 循环最多 `len(by_stem)+1` 次（`110`）：
   - `converted` = 状态为 PASS/WIP 的 stem 集（`111-113`）。
   - 对**未转换**的每个 stem，遍历它（任一形态）的 `uses`；若该模块的 owner 在
     `converted` 里 → 记为 offender（`114-122`）。
   - 无 offender → break（`123-124`）。
   - 否则 `out[stem] = default if default != 'fortran' else 'TODO'`（`125-127`）。
     **注意**：`default='fortran'`（本流程的默认）时写的是 `'TODO'`；因为
     `CONVERTED_STATES` 只含 PASS/WIP，`select` 会把 `'TODO'` 当作 Fortran。
   - 追加一条 message（`128-132`）。
3. 返回 `Reconciled(state=out, demoted=sorted(set(demoted)), messages)`（`133-134`）。

「迭代到不动点」的理由：把 provider 降级可能连带使另一个早已转换的单元失去前提
（注释 `flip.py:98-99`；代码证实的是 for 循环 + 每轮重算 `converted`）。

`closure_violations`（`195-221`）是同一规则的**只读报告**版本，返回人类可读串。

### 4.4 `Selection.as_protocol`

`flip.py:144-154`：用选中的 `entries` 重建 `Protocol`，**products / generated_inputs /
own_roots / tests / support_files / build 全部来自 `source`**（即合并后的协议）。
这是 flat_cmake 的输入。

---

## 5. `scripts_v2/edd/reconcile.py` — `cpp_candidates` 的存在性/新鲜度

### 5.1 函数清单

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `ensure_current` | `(ctx, *, reset=False) -> bool` | **唯一**的重建触发点；返回是否触发了转换 | `30-45` |
| `_cpp_candidates_missing` | `(ctx) -> bool` | 目录不存在/无 `*.cpp`/无 `_pipeline_done` | `48-52` |
| `_reconcile_stale` | `(ctx, *, reset) -> bool` | 新鲜度比较并决定重建 | `55-93` |
| `_purge_stale_objects` | `(build_curr) -> int` | 删构建树里**全部** `*.o` | `96-114` |
| `_reconvert` | `(ctx, message, *, reset, regenerate) -> bool` | 删 `cpp_candidates` + 跑 f2c + 重生成 makefile | `117-134` |
| `check_and_reconcile` | `(ctx) -> bool` | `ensure_current` 的兼容别名 | `137-144` |

### 5.2 触发条件（回答「何时全量重建」）

`ensure_current`（`30-45`）只有两条路：

1. **缺失**：`_cpp_candidates_missing` 为真（目录不存在，或既无任何 `*.cpp`，又无
   `_pipeline_done` 哨兵）→ `_reconvert(..., regenerate=True)`（`42-44`；判据
   `48-52`）。
2. 否则 `_reconcile_stale`（`45`）。

`_reconcile_stale` 的比较（`55-93`）：

| 量 | 取值 | 行号 |
|---|---|---|
| `newest_py` | `newest_mtime(PROJECT_ROOT, 'src/**/*.py')` | `60` |
| `newest_rt_h` | `newest_mtime(PROJECT_ROOT, 'src/runtime/*.h')` | `61` |
| `oldest_cpp` | `oldest_mtime(cpp_candidates, '*.cpp', recursive=True)`；为 0 且有 `_pipeline_done` → 改用哨兵 mtime | `62-64` |
| `py_stale` | `newest_py > oldest_cpp` | `69` |
| `rt_stale` | `newest_rt_h > oldest_cpp` | `70` |

分支：
- `oldest_cpp == 0.0` → 返回 False（`66-67`，无从比较）。
- `py_stale` → **全量重建**（`72-74`，`_reconvert(regenerate=True)`）。
- `rt_stale` → **不重建源**，只删全部 `.o`（`_purge_stale_objects`）并写哨兵
  `_runtime_rebuild_done`（`75-92`）。哨兵 mtime ≥ `newest_rt_h` 则跳过，避免每次
  调用都重复 purge（`84-86`）。
- 都不 stale → False（`93`）。

### 5.3 `_reconvert` 的流程

`reconcile.py:117-134`：

1. `log.action(message, action=Action.F2C)`（`120`）。
2. `cpp_candidates` 存在 → `shutil.rmtree`（`121-123`）——**这是「全量」的来源**。
3. `f2c.run(ctx, reset=reset, force=False, explicit=False)`（`124`）。
4. `regenerate` 为真且 `ctx.builder` 存在 → `builder._regenerate_makefiles(ctx.build_curr,
   ctx.pass_wip_set(), ctx.fflags, ctx.cxxflags)`（`125-133`）。builder 不存在时
   （纯单元测试上下文）跳过（`130-131`）。

**唯一化**：所有 reconvert 决策都走 `ensure_current`，因此屏幕上的 `[F2C]` 行只有一处
产生（`_reconvert` 的 `log.action`，`120`；注释 `reconcile.py:9-16`）。

`build_and_bench` 的第一行就是 `reconcile.ensure_current(ctx)`（`build.py:89`），所以
「每次构建前先保证候选新鲜」是**单点**保证，而不是各流各自记得。

---

## 6. `scripts_v2/edd/dependency.py` — MODULE/USE 依赖图

### 6.1 `ModuleDependencies`

```python
@dataclass
class ModuleDependencies:                                   # dependency.py:27-35
    module_defs: dict[str, set[str]]       # stem → 它定义的模块名（小写）
    module_uses: dict[str, set[str]]       # stem → 它 use 的模块名（小写）
    module_to_stem: dict[str, str]         # 模块名 → 定义它的 stem
    module_consumers: dict[str, set[str]]  # 模块名 → use 它的 stem 集合
    order: list[str]                       # 消费者在前、生产者在后
```

| 方法 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `has_dependencies`（property） | `-> bool` | `bool(module_defs)` | `37-39` |
| `is_producer` | `(stem) -> bool` | stem 是否定义了模块 | `41-42` |
| `consumers` | `(stem) -> set[str]` | 该 stem 所有模块的消费者并集 | `44-48` |
| `producer_ready` | `(stem, statuses) -> bool` | 生产者是否可选 | `50-68` |
| `conversion_layers` | `() -> (dict[str,int], list[list[str]])` | 层划分 | `70-99` |

`producer_ready`（`50-68`）：非生产者恒 True；生产者要求**它每个模块的每个
project-internal 消费者**都是 `PASS`（跳过自身，`64-65`）。WIP/TODO/失败都算「仍是
Fortran 消费者」因而阻塞生产者（注释 `54-57`；代码即 `!= PASS`）。

`conversion_layers`（`70-99`）：层 0 = 无生产者依赖的 stem；生产者放在「它最深消费者」
的下一层（`86-93`）。同层内无 producer/consumer 边。返回 `(layer_of, groups)`。

### 6.2 模块级函数

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `build_line_counts` | `(all_sources, stem_to_subdir) -> dict[str,int]` | stem → 源代码行数 | `102-121` |
| `layered_groups` | `(deps, stems=None, counts=None) -> list[(layer, keys)]` | 调度顺序的唯一权威 | `124-154` |
| `_source_to_stem_key` | `(source_path, all_sources, stem_to_subdir, roots_hint=None) -> str｜None` | parse.json 源路径 → stem key | `157-178` |
| `_collect_use_stmts` | `(obj, uses: set) -> None` | 递归收集 `UseStmt.module_name` 与 `InterfaceBlock.uses` | `181-201` |
| `_collect_use_from_source` | `(source_path: Path) -> set[str]` | 从 Fortran 源直接扫 `USE` | `214-259` |
| `_topological_order` | `(stem_keys, module_defs, module_consumers) -> list[str]` | Kahn + 反转；环 → `ValueError` | `262-303` |
| `build_index` | `(cpp_candidates, stem_status, all_sources, stem_to_subdir, tree_roots=None) -> ModuleDependencies` | 从 parse.json 建索引 | `306-385` |

### 6.3 依赖图的推导与遍历顺序

**权威来源**：`<cpp_candidates>/.f2c_work/parse.json`（`dependency.py:315`）。文件不存在
→ 返回只带 `order=list(stem_status.keys())` 的空索引（`314`）。

`build_index` 流程（`306-385`）：

1. 读 parse.json（`319-322`）。
2. 对 `files[]` 的每个 `file_info`：取 `source_path`，映射成 stem key，且**必须在
   `stem_status` 里**，否则跳过（`326-333`）。
3. 遍历 `units[]`：`Module` 的 `name` → `defines`；其余递归 `_collect_use_stmts` →
   `uses`（`335-342`）。
4. **补扫**：`if not uses and defines` → `_collect_use_from_source`（`349-351`）。
   原因：parse.json 会把 `*_Interface.f90` 的 `USE` 丢掉（其 AST body 只有
   InterfaceBlock），丢掉这些边会让生产者被提前晋级，混合构建随后报
   `Cannot open module file 'bandit_module.mod'`（注释 `214-224`；代码即 `349-351`）。
5. `module_to_stem`：同一模块被两个 stem 定义 → `raise ValueError`（`358-367`）。
6. `module_consumers`：由 `module_uses` × `module_to_stem` 反查，排除自环（`369-374`）。
7. `order = _topological_order(...)`（`376-378`）。

**遍历顺序**：`_topological_order`（`262-303`）用 Kahn 算法（边 producer→consumer）
产出生产者在前，再 `list(reversed(order))` → **消费者在前、生产者在后**（`303`）。
环 → `ValueError("MODULE/USE dependency cycle detected: ...")`（`298-302`）。

`layered_groups`（`124-154`）：拿 `deps.conversion_layers()` 的 groups，逐层过滤
（`stems` 为 None 表示「全部」而非「空」）后按 `counts` 升序稳定排序，空的层整个省略
（`148-153`）。这是 `find_bad_apples`（批队列）与 `edd_loop`（逐个扫描）**共用的
唯一顺序权威**。

### 6.4 重启链（restart chain）——**不在本模块**

**事实**：`dependency.py` 里没有任何 restart-chain 概念（对
`scripts_v2/edd/dependency.py` grep `restart|chain` 只命中 `decision.py:118` 的一处
注释词）。重启链在**验证计划**里声明与执行：

- 声明：`VerificationPlan.chains`（`ALCorpora/alcorpora/verification_plan.py:270`），
  形状是 `chains.order[case_id] -> [前置 case_id,...]`，配套 `chains.carry`
  （`verification_plan.py:265-270`、校验 `521-567`）。
- 执行：`suite.py` 给链成员绑定**链自己的**工作目录
  （`ALCorpora/alcorpora/verify/suite.py:113-117`、`509`），使前置案例的中间状态
  （例如 `.sof1`）落进链目录，供后继案例读取。

所以：**`dependency.py` 管的是「stem 之间的 MODULE/USE 顺序」；重启链管的是「验收案例
之间的举行顺序」，两者是不同的图、不同层**。NASTRAN-95 的 19 条重启链在验收计划里，
不在 EDD 调度里。（另见仓库记忆条目：重启链不可从构建产物推导，只能声明。）

---

## 7. `scripts_v2/edd/verify.py` — `tests/` 套件的验收

> **先澄清一个常见误解**：这个模块**不解析、不执行语料的 `verification_plan`**。
> 语料验收走 `build.py:133` → `reference.run_benchmark_suite`（§8.6、§12.6）。
> `verify.py` 面向的是 `tests/` 目录那套回归套件（`runner.run_all`），服务于
> **gap 提取 / TDD 修复**这条线。

### 7.1 函数清单

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `_fortran_build_failure_diagnosis` | `() -> None` | 从活跃 build 日志打印编译器错误 | `19-42` |
| `verify_test_fails` | `(test_name, fc=None, int8=None) -> bool` | gap 必须 FAIL；Fortran 基线必须能建 | `45-72` |
| `verify_unit_test_fails` | `(test_file: Path) -> bool` | `pytest` 必须 FAIL | `75-91` |
| `verify_unit_test_passes` | `(test_file: Path) -> bool` | `pytest` 必须 PASS | `94-109` |
| `verify_test_passes_fortran` | `(test_name) -> bool` | Fortran 参考可执行/缓存输出存在 | `112-139` |
| `verify_regression` | `(entry, jobs=None) -> bool` | 单条目全 4 配置 PASS（排除黑名单） | `142-170` |
| `run_full_regression` | `(jobs=None, todo_path=None) -> None` | 全量跑 + 同步 todo_v2（无判定） | `173-189` |
| `sync_todo_v2_from_results` | `(results, todo_path=None) -> None` | 全量结果重建 todo_v2 | `191-219` |
| `sync_todo_v2_incremental` | `(results, todo_path=None) -> None` | 部分结果增量合并 | `222-245` |

### 7.2 判据与流程

`verify_test_fails`（`45-72`）：
1. `runner.run_all([test_name], fc=fc, int8=int8)`（`56`）。
2. 任一结果 `status == FORTRAN_BUILD_FAIL` → 打印 Fortran 构建诊断，返回 **False**
   （案例非法：参考基线都不工作，「alforce 失败」是假阳性）（`57-62`）。
3. 坏状态集 `bad = {NOT_FOUND, BUILD_FAIL, CONVERT_FAIL, CPP_BUILD_FAIL, DIFF, TIMEOUT}`
   （`63-64`）；任一命中 → 返回 True（`65-68`）；否则 False（`69-71`）。
   **注意**：`SKIP` 与 `PASS` 不算坏 → 返回 False（「案例通过，非法」）。

`verify_regression`（`142-170`）：
- `test = entry.test or entry.id`（`152`）。
- `results = runner.run_all([test], jobs=jobs)`（`154`）。
- 读黑名单，构造「相关配置」：排除 (gfortran 且 test 在 gfortran 组) 与 (ifort 且
  在 ifort 组) 的结果（`158-163`）。
- `ok = all(r.status == runner.PASS for r in relevant)`（`164`）。
- **黑名单配置被 runner 无条件 SKIP**，不能算信号（注释 `144-151`；代码即 `158-163`
  的过滤）。

`run_full_regression`（`173-189`）：跑全量 → `runner.save_results(results)` →
`sync_todo_v2_from_results(...)`。它**不作判定**，是否接受修复由调用方读
`todo_v2.yml` 的条目状态（`179-183`）。

`sync_todo_v2_from_results`（`191-219`）：`bl_all = set().union(*runner.load_blacklist().values())`
（`214`），调 `todo_v2.sync_with_results` 并写回（`215-216`）。

### 7.3 `runner.py` 里被本模块消费的事实（外部依赖）

| 事实 | 值 / 签名 | 行号 |
|---|---|---|
| `RunStatus` 枚举 | `PASS/DIFF/TIMEOUT/BUILD_FAIL/CONVERT_FAIL/CPP_BUILD_FAIL/FORTRAN_BUILD_FAIL/SKIP/NOT_FOUND` | `runner.py:82-95` |
| 模块级别名 | `PASS/DIFF/TIMEOUT/BUILD_FAIL` 是枚举成员；`CONVERT_FAIL/CPP_BUILD_FAIL/FORTRAN_BUILD_FAIL/SKIP/NOT_FOUND` 是**裸 str** | `runner.py:99-121` |
| `RunResult` | `test/fc/int8/status/elapsed/detail`；`.config` property；**无 `.id`** | `runner.py:127-138` |
| `run_all` | `(tests=None, fc=None, int8=None, jobs=None, mode='release', cc='g++', on_result=None) -> list[RunResult]`；默认 4 配置（ifort/gfortran × i4/i8） | `runner.py:1483-1561` |
| `discover_tests` | `-> list[str]`，扫 single/multi/codegen/unit/runtime | `runner.py:266-305` |
| `classify_test` | `(name) -> KIND_*` 字符串 | `runner.py:325-361` |
| `load_blacklist` | `-> {compiler: set[str]}`，`common` 并入 gfortran 与 ifort 两组 | `runner.py:383-401` |
| `compiler_short` | `(fc) -> Path(fc).stem` | `runner.py:162-163` |
| `CACHE_DIR` | `<repo>/tests/cache` | `runner.py:61` |
| 退出码契约 | 任一 FAIL/DIFF/TIMEOUT/BUILD_FAIL/NOT_FOUND → 非零 | `runner.py:7-8` |

---

## 8. `build.py` + `generic_builder.py` — 构建协议 → 编译/链接命令

### 8.1 `build.py` 函数清单

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `_binary_hash` | `(exe_path: Path) -> str` | 二进制 SHA-256 前 12 位 | `18-29` |
| `_purge_stale_module_files` | `(ctx) -> None` | 删 C++-模式 producer 的陈旧 `.mod` | `32-64` |
| `build_and_bench` | `(ctx, clean=False, prev_converted=None, incremental_override=None, keep_going=True) -> (bool,str,str,float)` | 构建 + 跑验收 | `67-160` |
| `write_stem_log` | `(ctx, key, output) -> Path` | 写 `f2c_log/<sub>/<stem>.log` | `163-168` |

`build_and_bench` 的顺序（逐行）：

| 步骤 | 代码 | 行号 |
|---|---|---|
| **先**保证 `cpp_candidates` 新鲜 | `reconcile.ensure_current(ctx)` | `89` |
| `state = {'stem_status': ctx.stem_status}` | | `92` |
| 删陈旧 `.mod` | `_purge_stale_module_files(ctx)` | `94` |
| `incremental` = `(not clean) and (override if override is not None else ctx.incr)` | | `96-97` |
| 构建 | `builder._build_mixed(ctx.build_curr, state, ctx.args.jobs, ctx.fflags, ctx.cxxflags, clean=..., incremental=..., cpp_candidates_dir=ctx.cpp_candidates, prev_converted=...)` | `98-102` |
| 失败 → `(False, build_output, '', 0.0)` | | `103-104` |
| 打印 `build OK` + `build hash: <sha12>` | | `108-119` |
| 跑验收 | `bench.run_benchmark_suite(None, cfg=ctx.cfg, origin_dir=ctx.origin_dir, keep_going=keep_going, build_dir=ctx.build_curr)` | `133-135` |
| `fail_details = bench.extract_fail_details(bench_output, bench_ok)` | | `138` |
| 时间：优先 `bench.parse_total_cpu`（CPU 秒），否则 wall | | `149-151` |
| 打印 `benchmark OK/FAIL` | | `152-158` |
| 返回 `(True, build_output, fail_details, bench_elapsed)` | | `160` |

**注意 `exe_path`**：`ctx.build_curr/'bin'/builder.BINARY_NAME`（`111`）**只用于构建身份
（hash）**，从不作为验收 target 传给计划（注释 `build.py:120-131`；代码证实：`133-135`
的调用**没有**传 `exe_path`，第一个参数是 `None`）。计划自己从
`target.dirs`/`target.product` 解析 target（`reference.py:65-113`）。

`_purge_stale_module_files`（`32-64`）：`module_names` = PASS+WIP stem 定义的模块
（`48-50`）；在 `ctx.module_dirs`（相对 `build_curr`）下删同名 `.mod`（`54-61`）。
`module_dirs` 为空 → 什么都不删（`54`）。

### 8.2 `generic_builder.py` 常量与数据结构

| 名称 | 值 / 字段 | 行号 |
|---|---|---|
| `DEFAULT_MODE_FLAGS` | `debug: ('-O0 -g', '-O0 -g -std=c++17')`；`release: ('-O2 -fno-automatic','-O2')`；`relwithdebinfo: ('-O2 -g -fno-automatic','-O2 -g')` | `57-61` |
| `BuildResult` | `ok: bool`，`output: str=''`（**全文**，不是尾部） | `64-75` |
| `CorpusLayout` | dataclass，见下表 | `78-209` |
| `_stem_object_names(stem)` | `(f'{base}.cpp.o', f'{base}.o')` | `248-258` |
| `_fortran_objects(stem)` | `(f'{base}.f.o', f'{base}.f90.o', f'{base}.F.o', f'{base}.F90.o', f'{base}.for.o', f'{base}.f77.o')` | `261-272` |

`CorpusLayout` 字段（`78-154`）：

| 字段 | 默认 | 来源（`builder_seam`） | 行号 |
|---|---|---|---|
| `target_dir` | — | `target_dir` | `82` |
| `protocol_fortran` | `'protocol_fortran.json'` | `protocol['fortran']` | `85` |
| `protocol_cpp` | `None`（= 派生） | `protocol.get('cpp')`（逃生舱） | `88` |
| `cpp_root` | `f'{TREE}/cpp_candidates'` | `cpp_root` | `90` |
| `runtime_include` | `''` | `runtime_include` | `92` |
| `capture_tree` | `None` | `build_plan.protocol_tree(cfg)` | `107` |
| `corpus_root` | `''` | `corpus_root` | `111` |
| `driver_pair` | `'gfortran->g++'` | `driver_pair` | `115` |
| `mode_flags` | `{}` | `mode_flags` / `flags` | `117` |
| `extra_includes` | `()` | `extra_includes` | `119` |
| `policy_flags` | `()` | `policy_flags` | `121` |
| `optimize` | `{}` | `optimize` | `125` |
| `object_rule` | `'source_name'` | `object_rule` | `128` |
| `fc` | `'gfortran'` | `fc` | `129` |
| `binary_name` | `''` | `binary_name` | `132` |
| `extra_fflags` | `''` | `extra_fflags`（**注意：`_build_fort` 不读它**） | `134` |
| `overlay` | `()` | `overlay` | `145` |
| `cmake_generator` | `'Ninja'` | `cmake_generator` | `146` |
| `config_dir` | `Path()` | `_config_dir` | `154` |

`CorpusLayout` 方法：`protocol_path(name)`（`156-161`，相对名按 `config_dir`）、
`load_fortran()`（`163-174`，缺失抛 `ProtocolError`）、`load_cpp()`（`176-188`，
`None` → 空 `Protocol()`）、`deployment(tree)`（`190-208`，构造 `Deployment`）。

### 8.3 `GenericBuilder` 函数清单

| 成员 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `SIGNATURE` | 9 元组 | 全语料唯一签名 | `283-285` |
| `__init__` | `(layout)` | `runtime_include` 为空 → `ProtocolError` | `287-293` |
| `BINARY_NAME`（property） | `-> str` | 声明优先，否则第一个 exe 产物名 | `296-311` |
| `_get_flags` | `(mode) -> (fflags,cxxflags)` | 声明的 mode flag 或 `DEFAULT_MODE_FLAGS` | `314-319` |
| `_setup_build_dir` | `(build_dir, cpp_candidates_dir=None)` | 建树 + 软链 `cpp_candidates` + 拷 overlay | `322-351` |
| `_deploy_overlay` | `(build_dir) -> None` | 拷 overlay 树（已存在则跳过） | `353-372` |
| `_state_map`（staticmethod） | `(f2c_state) -> dict` | 解开 `{'stem_status': ...}` 包装 | `375-387` |
| `_generate` | `(build_dir, state_map, *, default='fortran') -> (Path, Selection)` | **唯一**的选择表达式：写扁平 CMakeLists | `390-428` |
| `_regenerate_makefiles` | `(build_dir, converted, fflags='', cxxflags='') -> None` | 只表达选择，不构建 | `430-440` |
| `_discard_build_dir` | `(build_dir) -> None` | 删 `<tree>/build`（**在 generate 之前**） | `443-457` |
| `_cmake_build` | `(build_dir, jobs) -> BuildResult` | configure + `cmake --build` | `459-476` |
| `_build_fort` | `(build_dir, jobs, fflags, clean=False, extra_fflags='') -> (bool,str)` | 纯 Fortran 态 | `478-486` |
| `_build_mixed` | `(build_dir, f2c_state, jobs, fflags, cxxflags, clean=False, incremental=False, cpp_candidates_dir=None, prev_converted=None) -> (bool,str)` | 状态表态 | `488-510` |
| `_clear_stranded_objects` | `(build_dir, state_map, prev_converted) -> None` | 删改了阵营的 stem 的旧对象 | `513-535` |
| `_forget_build` | `(build_dir) -> None` | 删**派生**产物，留语料自带资源 | `537-566` |
| `_stem_compiled_as_cpp` | `(build_dir, stem, cpp_candidates=None) -> bool` | 「这棵树真的是从 .cpp 建的它吗」 | `569-598` |
| `_derive_cpp` | `(build_dir, fortran) -> Protocol` | 经 driver_pair 派生 C++ 协议 | `600-605` |
| `describe` | `() -> dict` | 自述为数据 | `608-624` |
| `_capture_tree(cfg)` | 模块级 | 委托 `build_plan.protocol_tree` | `627-640` |
| `main(argv=None)` | CLI 入口 | 离线构建一个状态 | `643-734` |
| `_split_pair(args,cfg,mode)` | 模块级 | `(fflags,cxxflags)` 单串 | `737-752` |

### 8.4 协议 → 命令的**唯一**表达式：`_generate`

`generic_builder.py:390-428`，逐行：

```
build_dir = build_dir.resolve()                        # 397
build_dir.mkdir(parents=True, exist_ok=True)           # 403
fortran  = layout.load_fortran()                       # 404  (必填)
cpp      = layout.load_cpp()                           # 406
if not cpp.compilation:                                # 407
    cpp = self._derive_cpp(build_dir, fortran)         # 408  ── 派生，非读取
merged   = merge_variants(fortran, cpp)                # 409  (protocol_variant.py:768)
rec      = flip.reconcile_state(                       # 413-415
              merged,
              flip._state_for_stems(state_map, flip.variants_of(fortran)),
              default=default)
print each rec.messages to stderr                      # 416-417
selection = flip.select(merged, rec.state, default=default)   # 418
from scripts_v2.protocol_variant import cpp_driver      # 424
flat_cmake(selection.as_protocol(merged), tree=build_dir,
           extra_includes=[layout.runtime_include],
           cxx_driver=cpp_driver(layout.driver_pair))    # 425-427
return build_dir / 'CMakeLists.txt', selection          # 428
```

要点：
- **C++ 协议是派生的**（`407-408`）。只有当语料声明了手写 `protocol_cpp` 时才读取
  （`protocol_cpp is None` → 空 → 派生；`load_cpp`，`176-188`）。派生经
  `protocol_variant.to_cpp(proto, driver_pair, layout.deployment(build_dir))`
  （`_derive_cpp`，`600-605`）。
- `merge_variants` 把两种形态并成一个以 stem 为键的协议，`products/generated/own_roots/
  tests/support_files` 取自 Fortran 侧（`protocol_variant.py:768-797`）。
- **分层规则在生成时再次应用**（`413-415`）：因为 `_regenerate_makefiles` 会被
  `reconcile` 直接调用，而此时循环不在这里（注释 `410-412`；代码即 `413`）。
- `flat_cmake` 收到的 `extra_includes` 只有 `runtime_include` 一个（`426`）。

### 8.5 构建流程与「被忽略的参数」

`_build_fort`（`478-486`）：

```
self._setup_build_dir(build_dir)                 # 481
if clean: self._discard_build_dir(build_dir)     # 482-483
self._generate(build_dir, {}, default='fortran') # 484
r = self._cmake_build(build_dir, jobs)           # 485
return r.ok, r.output                            # 486
```

`_build_mixed`（`488-510`）：

```
build_dir = Path(build_dir)                              # 499
self._setup_build_dir(build_dir, cpp_candidates_dir)     # 500
if clean and not incremental: self._discard_build_dir()  # 501-502
state_map = self._state_map(f2c_state)                   # 503
self._generate(build_dir, state_map)                     # 504
_warn_on_unmatched_state(state_map, self.layout)         # 505
r = self._cmake_build(build_dir, jobs)                   # 506
if r.ok and prev_converted is not None and not clean:
    self._clear_stranded_objects(build_dir, state_map, prev_converted)  # 507-509
return r.ok, r.output                                    # 510
```

**事实（重要）**：`fflags` / `cxxflags` / `extra_fflags` 在 `_build_fort` 与
`_build_mixed` 的函数体里**一次都没被引用**（`478-510` 全可见）。也就是说，这条
replay 路径下**mode flag（`DEFAULT_MODE_FLAGS`）对实际编译不生效**；真正决定命令行的
是 **协议里记录的 verbatim 命令** + 派生 C++ 协议时注入的 `policy_flags`/mandatory
flags（见 §8.7）。`build_and_bench` 仍然从 `ctx` 取并传入这两个参数
（`build.py:99`），但它们止步于签名。

**推论（标注为推论）**：`-falign-functions=64` 之所以能进入构建，是因为它在语料
config 的 `policy_flags` 里（`f2c_mystran.json` 等），由
`protocol_variant.cpp_flags_for` 注入**转换后的 C++ 命令**（`protocol_variant.py:327-332`）。
Fortran 侧的编译命令是**逐字重放的捕获命令**，本流程中没有任何地方把 `policy_flags`
加进去。因此「Fortran 侧也带 `-falign-functions=64`」这一点，若成立，只能来自**协议
捕获时记录的原始命令**，而不是来自 `policy_flags`。
（`AGENTS.md` 云云「Both the generated C++ and Fortran are compiled with
`-falign-functions=64`（the corpus config's `policy_flags`）」——**代码未证实** Fortran
侧经由 `policy_flags` 获得该 flag。`fno-strict-aliasing` 同理。）

### 8.6 `_setup_build_dir` / `_cmake_build` / `_discard_build_dir`

- `_setup_build_dir`（`322-351`）：mkdir；`_deploy_overlay`（`332`）；把
  `cpp_candidates_dir`（或 `target_dir/cpp_candidates`）**软链**成
  `<build_dir>/cpp_candidates`（`333-345`）；符号链接失败只 `print` 到 stderr，不致命
  （`346-351`）。
- `_discard_build_dir`（`443-457`）：删 `<build_dir>/build`。**必须在 `_generate`
  之前**——`_generate` 会写 `<tree>/build/CMakeFiles/*.rsp` 响应文件，而记录的链接命令
  会读它们（注释 `443-454`；`configure` 目标路径 `_cmake_build` 用 `build_dir/'build'`，
  `459-460`，两条一致）。
- `_cmake_build`（`459-476`）：
  `['cmake','-S',build_dir,'-B',build_dir/'build','-G',layout.cmake_generator]`，
  timeout 1800（`462-465`）；失败 → `BuildResult(False, 'CONFIGURE_FAIL:\n...')`
  （`466-468`）；然后 `['cmake','--build',bdir,'--parallel',str(max(1,jobs))]`，
  timeout 7200（`469-472`）；失败 → `BuildResult(False,'BUILD_FAIL:\n...')`（`474-475`）。

### 8.7 `policy_flags` / `DEFAULT_MODE_FLAGS` / `-DF2C_NO_BLAS` / `-falign-functions=64`

- `DEFAULT_MODE_FLAGS`（`57-61`）是 `_get_flags`（`314-319`）在语料未声明 mode_flags
  时的回退；本仓库三语料**均未声明** `mode_flags`/`flags`（对照 `f2c_*.json`），所以
  `_get_flags` 走回退，`ctx.fflags/cxxflags` = 上表 release 一列（若 `--mode release`）。
  **但这些值不影响实际编译命令**（§8.5）。
- `policy_flags`（语料 config）→ `CorpusLayout.policy_flags` → `Deployment.policy_flags`
  （`generic_builder.py:198`）→ `protocol_variant.cpp_flags_for` 的**第一段**
  （`protocol_variant.py:327`）。顺序是**语料策略在前、强制集在后**（注释
  `protocol_variant.py:320-326`；代码即 `327-332`），因为「后写者胜」。
- `-DF2C_NO_BLAS` 就在 `policy_flags` 里（三语料 config），因此它随 `cpp_flags_for`
  进入**转换单元**的命令行，`intrinsics.h`/`array_intrinsics_v2.h` 的 MATMUL 走可移植
  内核（AGENTS.md 有实测表）。
- `-falign-functions=64` 同上进入 C++ 命令行；Fortran 侧见 §8.5 的推论。

### 8.8 驱动映射（driver_map）

位置：`scripts_v2/data/driver_map/{drivers,pairs}/*.json`。已有 drivers：
`clang++.json`/`g++.json`/`gfortran.json`/`icpc.json`/`ifort.json`；pairs：
`gfortran-g++.json` 等 6 个。

`protocol_variant._pair(pair)`（`150-199`）合并出「这张表」：

| 字段 | 取自 | 行号 |
|---|---|---|
| `keep` | **目标** driver 的 `keep` | `181` |
| `drop` | **源** driver 的 `drop` | `182` |
| `structural_pair` / `structural_single` / `value_flags` / `module_dir` | 源 driver | `183-186` |
| `defines` | 源 driver | `187` |
| `cpp_std` / `runtime_flags` | 目标 driver | `188-189` |
| `driver` | 目标 driver 的 `name` | `191` |

pair 文件可覆盖 `cpp_std`/`runtime_flags`/`defines`，不能发明新字段（`194-197`）。
`cpp_driver(pair)`（`138-147`）是外部唯一需要单独取的一格：转换产物的**链接驱动**。

`_split_flags`（`501-570`）逐个 token 决定 keep/drop：先 `module_dir`（连操作数一起丢，
`530-537`）、`value_flags`（保留 flag+值，`542-545`）、`structural_pair`（丢两格，
`546-548`）、`structural_single`/非 flag（`549-552`）、`optimize` 重映射键（丢，
`559-562`）、然后 `startswith(drop)` → drop、`startswith(keep)` → keep、否则 drop 并
报告（`563-569`）。**白名单**：没见过的 flag 一律丢（注释 `505-510`）。

### 8.9 扁平 CMake：`flat_cmake` 与 `@{objects}` / `${TREE}`

`flat_cmake(protocol, *, tree, extra_includes=(), cxx_driver='', name='CMakeLists.txt')`
（`ALCorpora/alcorpora/flat_cmake.py:74-125`）写一份**自包含**的 `CMakeLists.txt`，
把协议里每条命令**逐字重放**：

- 每个单元一条 `add_custom_command(OUTPUT <obj> WORKING_DIRECTORY <dir> COMMAND ...
  DEPENDS <源/上游对象> VERBATIM)`（`flat_cmake.py:211-267`）。两段式单元（preprocess
  + compile）重放两段（`247-258`）。
- 每个产物一条 `add_custom_command` 跑记录的链接命令（`270-318`），外加
  `add_custom_target(_replay ALL DEPENDS ...)`（`320-323`）。
- 生成源：`_generated_rules` + `add_custom_command`（`184-209`）。
- 测试登记：`enable_testing()` + `add_test(...)`（`398-471`）。

**`@{objects}`**（`flat_cmake.py:696-753`）：产物记录的链接命令里，对象位置可能写作占位符
`@{objects}`。它由**选中的单元**解析——因为「一个单元换语言后，`.f.o` 不再是它现在产出的
`.cpp.o`」（注释 `696-702`；代码即 `733-743` 把 `@{objects}` 换成相对路径空白连接的对象
列表）。同时，若某成员被转换（`'cpp' in member_langs`）且产物是 exe/共享库，则用
`_relink_with_cxx_driver` 换 argv[0] 为 C++ 驱动并**追加** Fortran 运行时（`744-787`）。

**`${TREE}`**（`alcorpora/tree_anchor`，经 `private_protocol` 再导出，
`private_protocol.py:57-58`）：`flat_cmake._expand(text, tree)`（`538-550`）展开占位符，
并且**拒绝残留的 `${...}`**——CMake 会把残留的 `${...}` 读成它自己的（空）变量，路径
静默丢根（`546-549`）。`_cmake_string`（`553-554`）只把反斜杠换成正斜杠。

### 8.10 `--project-root` / `--cpp-candidates` / `--f2c-state` 的耦合

`generic_builder.main`（`643-734`）：

| 参数 | 作用 | 行号 |
|---|---|---|
| `-b/--build-dir`（必填） | 构建树 | `654-655` |
| `--config`（必填） | 语料 `f2c_<name>.json` | `656-657` |
| `--mode`（默认 release） | mode | `658` |
| `-j/--jobs`（默认 0） | 并行度 | `659` |
| `--clean` | 丢弃 CMake build 目录 | `660` |
| `--f2c-state` | 状态表；**缺省 → 纯 Fortran** | `661-662` |
| `--project-root` | 覆盖 `cfg['corpus_root']` | `663-664`、`673-674` |
| `--cpp-candidates` | 覆盖 `cfg['cpp_root']` | `665`、`675-676` |
| `--extra-fflags` / `--extra-cxx-flags` | 传给 `_split_pair` | `666-667` |

**耦合（与 AGENTS.md 的告诫一致）**：

```
if args.f2c_state is None:                       # 719
    builder._build_fort(args.build_dir, jobs, fflags, clean=..., extra_fflags=...)   # 720-722
else:                                            # 723
    state = json.loads(...)                      # 724
    builder._build_mixed(..., cpp_candidates_dir=args.cpp_candidates)                # 725-728
```

即：**`--cpp-candidates` 只在同时给了 `--f2c-state` 时才起作用**；单独给它会走纯
Fortran 分支，产出一个「看着合理」的纯 Fortran 二进制而不报错。

**`--project-root`（corpus_root）** 的用途：源在构建树之外时，语料自己的源根；
`Deployment.corpus_root` 参与 `placement_roots()`（`protocol_variant.py:272-295`）。
在流内（`layout_from_config`）它取 `cfg.get('corpus_root','')`（`builder_seam.py:99`）。

---

## 9. `scripts_v2/edd/builder_seam.py` — 构建器接缝

### 9.1 函数清单

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `declares_protocol` | `(cfg: dict｜None) -> bool` | `bool((cfg or {}).get('protocol'))` | `26-32` |
| `layout_from_config` | `(cfg, *, target_dir: Path, args=None) -> CorpusLayout` | config → `CorpusLayout`（部署事实的**唯一**读取点） | `35-117` |
| `builder_for` | `(cfg, *, target_dir, args=None) -> GenericBuilder` | 无 protocol → 报错退出；否则返回唯一构建器 | `120-135` |

### 9.2 接缝的语义

- `builder_for`（`120-135`）：`declares_protocol(cfg)` 为假 → `log.action(ERROR)` +
  `raise SystemExit(1)`（`128-132`）；否则
  `GenericBuilder(layout_from_config(cfg, target_dir=target_dir, args=args))`
  （`133-135`）。
- **没有第二条臂**：三个 per-corpus builder 模块已删，退化为「报错而不是静默回退」
  （注释 `builder_seam.py:1-14`；代码证实只有一个 import 分支）。

`layout_from_config` 的读取点（逐键，`35-117`）：

| 步骤 | 代码 | 行号 |
|---|---|---|
| `protocol` 是 str → `{'fortran': protocol}` | | `48-50` |
| `runtime_include` 相对化到 `_config_dir`（或 `_repo_root`，或本文件上溯 3 级） | | `54-59` |
| `tree_root` 相对化 | | `62-63` |
| `capture = build_plan.protocol_tree(cfg)` | | `70-71` |
| `mode_flags = dict(DEFAULT_MODE_FLAGS)`；有 `mode_flags` → update；有 `flags` → 同时写 release 与 relwithdebinfo | | `73-81` |
| 构造 `CorpusLayout(...)`，字段见 §8.2 | | `83-117` |

**歧义点**：`protocol` 既可能是路径字符串（`'fortran'` 键），也可能是
`{'fortran':..,'cpp':..}` 字典；`layout_from_config` 接受后者（`48-50`、`90`、`96`）。
本仓库三语料都写的是**字符串**形式（`f2c_*.json` 的 `protocol`）。

---

## 10. `scripts_v2/edd/agent.py` — 外部 agent 调用

### 10.1 函数清单

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `_agent_timeout_min` | `() -> int` | 读根 config `edd.agent_timeout_min`，默认 120；0/缺失 → 0 | `20-30` |
| `run` | `(prompt, label, root, agent=None, continue_session=False, log_path=None, timeout=None) -> int` | 统一调用并记日志 | `33-56` |
| `agent_name` | `(agent=None) -> str` | `load_agent_config(agent)['name']` | `59-60` |

### 10.2 调用链与 prompt 填词

`agent.run`（`33-56`）：
1. `log.action(f"{label} ...", action=Action.AGENT)`（`44`）。
2. `timeout is None` → `tm = _agent_timeout_min()`；`timeout = tm*60 if tm>0 else None`
   （`45-47`）。
3. `rc = run_agent(prompt, agent=agent, cwd=root, continue_session=..., log_path=...,
   timeout=...)`（`48-50`）。
4. 打印 `rc`（`51-55`）。

底层 `scripts_v2/util/agent_runner.py`：

| 函数 | 作用 | 行号 |
|---|---|---|
| `load_agent_config(name, config_path=None)` | 从根 `config.json` 的 `agent[]` 取 profile；找不到名字回退第一个；配置非法回退 `{'name':'default','args':['opencode','run','{prompt}']}` | `39-68` |
| `list_agent_names` | 所有具名 profile；兜底 `['opencode']` | `71-91` |
| `_build_command(args, prompt, continue_session)` | 替换 `{prompt}`；`{continue}` → `--continue` 或丢弃（丢弃时删掉整个空 arg） | `203-213` |
| `_stream_process(proc, out, timeout)` | select 轮询逐行落地；超时 → `killpg` + 返回 **124** | `111-151` |
| `_kill_group(proc)` | SIGTERM 到进程组，10s 后 SIGKILL | `154-176` |
| `_spawn(cmd, env, cwd)` | `start_new_session=True`，stdout/stderr 合并，stdin DEVNULL | `179-200` |
| `run_agent(...)` | 组装并执行；有 `log_path` 则写头（时间/profile/命令）与尾（时间/rc） | `216-277` |

prompt 模板**不由 agent.py 填词**——它只收现成字符串。填词在
`fix.et_task_prompt`（§1.6）。`label` 用于屏幕标记与日志名。

`edd/fix.py:_run_tdd`（`70-107`）用 `subprocess.Popen` 起
`tdd_loop.py --agent <profile>`，并把子进程 stdout 用线程泵回 `sys.stdout`
（因为 `edd_loop` 已 `dup2` 了 fd 1/2 到日志）（`85-107`）。

---

## 11. `scripts_v2/edd/f2c.py` — 转译器调用封装

### 11.1 常量与函数清单

| 名称 | 值 / 签名 | 职责 | 行号 |
|---|---|---|---|
| `RUN_PIPELINE` | `<repo>/scripts_v2/run_pipeline.py` | 管线入口 | `19` |
| `GEN_SNAPSHOT` | `'_gen_snapshot.json'` | 生成物哈希快照文件名 | `20` |
| `_hash_cpp_tree` | `(cpp_candidates) -> dict[str,str]` | 每个 `.cpp` 的 SHA-256[:16] | `23-31` |
| `_check_gen_snapshot` | `(cpp_candidates) -> None` | 与上次快照比对，变了就 WARN | `34-63` |
| `_write_gen_snapshot` | `(cpp_candidates) -> None` | 写下当前哈希 | `66-69` |
| `run` | `(ctx, reset=False, force=False, targets=None, timeout=None, explicit=False) -> None` | 全流程 | `72-192` |

### 11.2 `run` 的流程（逐段）

| 段 | 代码 | 行号 |
|---|---|---|
| 从**已解析计划**取源 | `from_plan(cfg)` → `(all_sources, stem_to_subdir)` | `85-88` |
| 统计每目录文件数并打印 | | `89-95` |
| 非 reset 且状态文件存在 → 读并打印 PASS/WIP 数 | | `98-108` |
| 生成状态：`convert_project.generate_state(all_sources, stem_to_subdir, existing)` | | `109` |
| 写 `f2c_state.json` | | `114-117` |
| `targets` 过滤（按 stem） | | `120-127` |
| **哨兵**：`_pipeline_done` 存在且非 explicit/force → 直接返回 | | `130-135` |
| `force` → 删 `cpp_candidates`；否则 `_check_gen_snapshot` | | `137-142` |
| 跑管线：`convert_project.run_pipeline(sources, cpp_candidates, cfg, timeout)` | | `145-146` |
| 整理产物：`organize_pipeline_output` | | `147` |
| 写快照 + touch `_pipeline_done` | | `148-149` |
| 解析失败：`parse_pipeline_failures` → 逐 key 标 `F2C_FAIL` | | `152-169` |
| 汇总 `.cpp` 覆盖数 | | `172-192` |

失败标记的键匹配（`159-163`）：
`Path(key).with_suffix('').as_posix() in pipeline_failed`，且当前状态不在
(PASS, F2C_FAIL) 才改——**按目录限定后缀**，避免同名文件误标（注释 `157-158`；代码即
`160-162`）。

### 11.3 底层 `convert_project.run_pipeline` 实际命令

（`convert_project.py:269-310`，经子代理逐行核对）

```
[sys.executable, <repo>/scripts_v2/run_pipeline.py,
 '--to-step', 'transpile',
 '--fc', cfg['fc'],
 '--output-dir', <cpp_candidates>,
 '--force',
 (每个 include_dirs → '--include-dir' <d>),
 *cfg['pipeline_args'],                         # 逐字追加
 ('--compile-commands' <cc> 若声明),
 (每个 tree_roots → '--tree-root' <r>),
 *sources]                                      # 位置参数
```

- 解释器 = `sys.executable`（**不是**硬编码 `pypy3`/`python3`）。
- **没有并行**：单个 `Popen` + 一个 drain 线程；`convert_project.main` 的 `--jobs`
  与该路径无关。
- 日志：`<cpp_candidates>/../pipeline.log`，含 `# command:` 头与 `# return code:` 尾；
  非 0 → `sys.exit(1)`。

### 11.4 `f2c_state.json` 的写者边界

`f2c.run` 会**直接写**状态文件（`f2c.py:115`），字段来自
`convert_project.generate_state`（`{'stem_status': {...}, 'updated': ...}`）。
`state.save_state` 的 tripwire 只约束 `ctx.save()` 这条路径（`state.py:121-128` 的
assert），**`f2c.py` 不经过 `state.save_state`**，没有该断言。（AGENTS.md 云云
「只有 `edd_loop.py` 可以写 `f2c_state.json`」——`f2c.py:115` 是同一进程内的一次
直接 `write_text`，不构成外部进程写；但「只有 edd_loop 写」这一说法在**代码层**并不
精确，写点还有 `f2c.py:115`、`f2c.py:167`。）

---

## 12. 支撑模块（只记与本篇交互的部分）

### 12.1 `scripts_v2/build_plan.py`

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `instance_tree` | `(tree_root, instance, mode='release') -> Path` | 实例名 → 树路径；未知名且树不存在 → `ValueError` | `36-68` |
| `capture_tree` | `(cfg) -> Path｜None` | `tree_root / origin_instance`；越界（绝对/含 `..`）→ `ValueError` | `71-96` |
| `protocol_tree` | `(cfg) -> Path｜None` | `capture_tree(cfg) or tree_root` | `99-106` |
| `roots_from_config` | `(cfg) -> list[Path]｜None` | 从协议推根 | `109-127` |
| `own_sources` | `(proto, sources) -> list` | 按 `own_roots` 收窄到「语料自己的单元」；一个都不匹配 → `ValueError` | `130-183` |
| `resolve` | `(cfg, project_dir=None) -> dict` | 写 `sources/tree_roots/source_to_dir/file_flags/cc_roots/compile_facts/fc` | `186-317` |
| `from_plan` | `(cfg) -> (list[Path], dict)` | 读已解析计划；缺键 → `ValueError` | `320-336` |
| `flags_for` | `(plan, source) -> FileCompileFlags` | 单文件 flags | `339-342` |

`resolve` 会：缺 `protocol` → `ValueError`（`225-229`）；协议文件不在则尝试
`<proto>.gz` 并解压（`246-250`）；`own_sources` 收窄（`270-271`）；
`cfg['compile_facts'] = build_compile_facts(...)`（`285-296`）；
`if 'fc' not in cfg and cmds: cfg['fc'] = cmds[0].flags.compiler`，再
`cfg.setdefault('fc','gfortran')`（`311-313`）。

### 12.2 `scripts_v2/protocol_variant.py`

`OBJECT_RULES`（`65-75`）：`source_name` → `'{source_name}.o'`（CMake；两形态不撞名）、
`stem` → `'{stem}.o'`（手写 make）。`Deployment`（`202-295`）是「协议装不下的部署事实」；
`placement_roots()`（`272-295`）从协议推放置根，`capture_tree` 区分「记录的树」与
「正在构建的树」。`cpp_flags_for`（`314-344`）、`object_path_for`（`349-376`）、
`converted_source_for`（`441-477`）、`in_tree_space`（`480-496`）、`to_cpp`（`685-765`）、
`merge_variants`（`768-797`）。`to_cpp` 把转换单元的 `provides=()` / `uses=()` /
`preprocess=''`（`725-732`）——这就是分层规则的来源（§4.3）。

### 12.3 `ALCorpora/alcorpora/private_protocol.py`

`canonical_stem`（`88-100`，只去一个**尾部**扩展名，**保留大小写**）；
`CompileEntry`（`105-216`）字段 `directory/command/file/output/arguments/stem/provides/
uses/language/preprocess`；`Protocol`（`354+`）方法 `to_json/from_json/save/load/problems`；
`PROTOCOL_VERSION = 1`（`64`）。

### 12.4 `ALCorpora/alcorpora/flat_cmake.py`

见 §8.9。补充：`flat_cmake` 还写产品 `rspfiles`（`110-124`）——把每个产品的成员对象
逐行写进响应文件，因为记录的命令里有 `@...rsp` 操作数（注释 `107-109`）。

### 12.5 `ALCorpora/alcorpora/verification_plan.py`（验收计划的 schema）

- `VerificationPlan`（`240-274`）字段：`plan_version`、`target`、`protocol`、`cases`、
  `inputs`、`staging`、`run`、`produced`、`golden`、`assertions`、`chains`、`report`、
  `summary`、`provenance`、`comment`。
- `Target`（`86-122`）：`kind` ∈ {`product`,`tree`}、`product`、`dirs`（候选目录，按名解析、
  多于一个命中就拒绝）。
- `Run`（`125-170`）：`kind` ∈ {`process`,`suite`}、`argv`、`cwd`、`jobs`、
  `exit_accept`、`case_timeout_s`。
- `Golden`（`173-203`）：`source` ∈ {`reference_run`,`none`}、`root`（`{origin}`/`{results}`）、
  `path`、`stamp`。`source=='reference_run'` 表示「把参考构建跑一遍本计划，其输出即 golden」。
- `assertions` 的 `kind` ∈ {`artifact`,`text_lockstep`,`field_assertion`,`metric`,
  `self_report`,`suite`}（`214-224`）；`drop`/`keep`/`mask`/`rtol`/`atol` 是**逐断言**键，
  非顶层。
- `chains`（`265-270`）：`order[case_id] -> [前置 case_id]`，配 `carry`。
- `load`（`338-361`）支持 `.gz`。

### 12.6 `ALCorpora/alcorpora/verify/suite.py` 与 `reference.py`（验收执行）

`reference.py`：

| 函数 | 作用 | 行号 |
|---|---|---|
| `plan_path(cfg)` | `<协议目录>/verification_plan.json` | `34-39` |
| `load_plan(cfg)` | 无计划 → `None`；有 `.gz` 也接受 | `42-54` |
| `resolve_product` / `resolve_tree` | 按 `target.dirs` 候选解析 target | `65-113` |
| `plan_env(plan, build_dir, cfg, origin_dir, exe_path)` | 构造 `suite.Env`；target 由**计划**决定 | `116-149` |
| `run_benchmark_suite(exe_path, cfg, origin_dir=None, keep_going=False, timeout=1800, build_dir=None)` | `load_plan` → `_run_planned`；**无计划时返回 `('', True)`** | `170-191` |
| `parse_total_cpu` | 读 `Benchmark Total CPU time:` 行 | `194-212` |
| `extract_fail_details` | 收集 `CRASHED/TIMEOUT/SLOW/FAIL ` 行，`'; '` 连接 | `215-222` |
| `ensure_origin` | 参考构建 + 跑计划一次捕获 golden | `351-453` |

`suite.py`：`Env`（`62-80`：`target/tree/origin/results/jobs/cases_root/protocol_tests/home`）；
`run(plan, env, only=None) -> SuiteResult`（`975`）；
`ensure_reference(plan, env) -> int`（`1294-1335`，返回捕获的 golden 数，0 = 不可用）；
`origin_ready(plan, env) -> bool`（`1264-1282`，要求**全部** case 都有 golden）；
判定在 `_check_assertions`（`854-920`）与 `_finish`（`1163-1181`）；`rtol` 默认
`compare.DEFAULT_RTOL=0.05`、`atol=0.5`（`compare.py:43-44`）；`metric` 默认
`ratio=1.10`（`suite.py:892`）。`RESULTS_DIR='benchmark_results'`
（`alcorpora/output_layout.py:56`）。

**`SLOW` 的实情（可证）**：`suite.py` 里 **没有任何地方给 `verdict` 赋 `'slow'`**
（`grep 'verdict='` 无命中；`slow` 只出现在 `_count` 的 `'slow': 0`（`1217`/`1221`）、
render 分支（`1248`）与类型注释（`97`））。`counts.BenchCounts.parse` 把
`startswith('SLOW')` 计入 `timeout`（`counts.py:62-63`）。因此**在计划路径上
`STATE_SLOW` 实际上是死状态**；`SLOW` 只可能来自旧路径/文本。

### 12.7 `ALCorpora/alcorpora/verify/counts.py`

`BenchCounts`：`p`、`diff`、`timeout`、`crash`、`total`（`46-53`）；`parse`（`54-77`）
按行累加 crash/timeout(+slow)/diff，PASS/TOTAL 取**最后**一次匹配（`_int_of`，`36-43`）；
`is_clean`（`79-88`）要求 crash=timeout=diff=0 且 p>0。

### 12.8 `state.py`（状态机，被本篇多处引用）

`StemState`（`15-40`）：PASS/WIP/TODO/BUILD_FAIL/DIFF/TIMEOUT/SLOW/CRASHED/F2C_FAIL；
`is_pass/is_fail/is_runtime_fail/is_terminal`；`RUNTIME_FAILS`（`44-45`）、
`ALL_FAILS`（`46-47`）；`STATE_FILE='f2c_state.json'`（`66`）；
`BASELINE_KEY='baseline/baseline'`（`70`，加载时过滤、不入盘）；
`load_state`（`109-118`，归一化 legacy `'FAIL'`）；`save_state`（`121-128`，带
tripwire assert）；`reset_all`/`reset_retry`（`131-142`）。

---

## 13. 端到端时序（含判据落点）

```
① 前置
   config.load_config(f2c_<corpus>.json, resolve_plan_now=False)      config.py:65
   （协议缺失时会尝试 <proto>.gz 解压）                                build_plan.py:246-250
   EddContext(cfg, args)                                              context.py:25
       ├─ Tuning.load()                                               config.py:41
       └─ builder_seam.builder_for → GenericBuilder                   builder_seam.py:120

② 每个 stem
   decision.select_next_stem / advance_next                           decision.py:33 / 72
   （依赖感知：producer 须等消费者全 PASS）                            dependency.py:50-68

③ 构建前：候选新鲜度
   reconcile.ensure_current(ctx)                                      reconcile.py:30
       ├─ 缺失/空 → rmtree + f2c.run + _regenerate_makefiles          42-44 / 117-134
       └─ src/*.py 更新 → 同上；src/runtime/*.h 更新 → 只删 .o         72-92

④ 转译（触发时）
   f2c.run → convert_project.run_pipeline                             f2c.py:72 / 145
       → scripts_v2/run_pipeline.py --to-step transpile ...            convert_project.py:275-294
       → organize_pipeline_output，写 _pipeline_done，标 F2C_FAIL       f2c.py:147-167

⑤ 构建
   build.build_and_bench → builder._build_mixed                       build.py:67 / generic_builder.py:488
       → _generate：load_fortran + _derive_cpp(protocol_variant.to_cpp)
         + merge_variants + reconcile_state + select
         + flat_cmake(cxx_driver=cpp_driver(pair))                     generic_builder.py:390-428
       → cmake -S <tree> -B <tree>/build -G Ninja                      generic_builder.py:462-465
       → cmake --build <tree>/build --parallel N                       generic_builder.py:470-472

⑥ 验收
   bench.run_benchmark_suite(None, cfg, origin_dir, build_dir)        build.py:133
       → load_plan → suite.run(plan, plan_env(...))                    reference.py:188-191
       → 逐 case：run → 断言(diff/rtol) → verdict                     suite.py:854-920 / 1163-1181
       → 渲染 PASS/FAIL/CRASHED/TIMEOUT/SLOW + Benchmark Total CPU time suite.py:1231-1259
   fail_details = extract_fail_details(...)                           reference.py:215-222

⑦ 判定与落盘
   decision.classify(build_ok, fail_details, bc)                       decision.py:45
   ctx.stem_status[key] = 结果；ctx.save()                             context.py:88 → state.py:121
```

---

## 14. 事实性发现与陷阱清单

以下每条都是**读代码得到的事实或明确标注的推论**，值得改这一层的人先知道。

1. **`classify` 不看计数**：`bc`（`BenchCounts`）在 `decision.py:45-69` 全函数体未被引用；
   判定只看 `fail_details` 文本。
2. **mode flags 在 replay 路径上不生效**：`_build_fort` / `_build_mixed` 都收了
   `fflags`/`cxxflags`/`extra_fflags` 却**一个都没用**（`generic_builder.py:478-510`）。
   实际命令来自协议记录的 verbatim 命令 + 派生 C++ 时注入的 `policy_flags`。
   ⇒ `-falign-functions=64`（在 `policy_flags` 里）进的是**转换后的 C++ 命令**；
   Fortran 侧是否带该 flag 取决于协议捕获时记录的命令，`policy_flags` 不参与。
   （`AGENTS.md` 与 `docs` 关于「两侧都由 `policy_flags` 带 `-falign-functions=64`」
   的说法，**代码未证实** Fortran 侧这一半。）
3. **`--cpp-candidates` 必须与 `--f2c-state` 同用**：`generic_builder.py:719-728`，
   单独给会静默走纯 Fortran 分支。
4. **`_discard_build_dir` 必须在 `_generate` 之前**：响应文件由生成阶段写、构建阶段读
   （`generic_builder.py:443-457`）。
5. **`exe_path` 只做身份**：`build.py:111-119` 拿它算 hash；验收 target 由计划自己解析
   （`build.py:133-135` 不传 `exe_path`）。
6. **`SLOW` 在计划路径上是死状态**：`suite.py` 无 `verdict='slow'` 赋值点；
   `counts.parse` 把 `SLOW` 归入 timeout（`counts.py:62-63`）。`STATE_SLOW` 仍存在于
   `state.py` 与 `Tuning` 默认值里。
7. **`verify.py` 不跑语料计划**：它跑 `tests/` 套件（`runner.run_all`）。语料计划在
   `build.py:133`。
8. **重启链不在 `dependency.py`**：它在 `verification_plan.chains`（声明）与
   `suite.py`（执行）。`dependency.py` 只管 MODULE/USE。
9. **`_state_for_stems` 是「一尾多名」**：一个状态键可对应多个 stem（`flip.py:51-68`），
   因为它按 basename 匹配。
10. **对象名两形态不共用**：`flip.object_name_for` 给 `cmp.cpp.o` vs `f.o`
    （`flip.py:71-78`）；而 `NASTRAN-95` 用 `object_rule: stem`（一个 stem 一个对象名，
    `f2c_nastran95.json`），两种规则由 `protocol_variant.OBJECT_RULES` 声明。
11. **`GenericBuilder.__init__` 对 `runtime_include` 是硬要求**
    （`generic_builder.py:288-293`），`_setup_build_dir` 对软链失败只是告警
    （`346-351`）。
12. **`f2c_state.json` 有两个直接写点**：`f2c.py:115`（生成状态）与 `f2c.py:167`
    （标 F2C_FAIL），都不走 `state.save_state`，因此不受其 tripwire assert 约束。
    「只有 edd_loop 写」这一说法在代码层不精确。
13. **`context.py` 对 `args.mode` 有隐藏硬依赖**：`mode` 用 `getattr` 兜底（`38`），但
    `_get_flags(args.mode)` 直接取属性（`64`）——构造 `EddContext` 的 `args` 必须带
    `mode`。

**`待确认` 项**：

- `convert_project.run_pipeline` 里 `compile_commands` 分支的精确取键写法（是
  `cfg['compile_commands']` 还是 `cfg.get(...)`）；`build_plan.resolve` 已不再写该键
  （`build_plan.py:99-102` 注释），故该分支在 v2 流程中疑似恒不生效——未逐字核对源码。
- 三语料的 `origin_instance` 指向的树（如 `origin_release`）在 `instance_tree` 的
  「名字是真实存在的目录」分支（`build_plan.py:63-64`）与「名字以 `origin_` 开头」
  分支（`54-57`）之间如何取舍：两者对 `origin_release` 得到同一路径，**代码上无歧义**，
  但 `mode='debug'` 时 `origin_instance='origin_release'` 会解析到 release 树而非
  `origin_debug`——这是**声明优先**，与 `context.py:52-54` 的注释一致。
