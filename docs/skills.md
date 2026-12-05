# Skills — 逐行级开发设计文档

> **读者假设：完全不了解本项目的 agent。**
> 本文只描述 `.github/skills/` 与 `ALCorpora/skills/` 下的 **skill**：它们的契约、
> 输入、流程、脚本接口、以及**明确禁止**的行为。
>
> 证据纪律（本文的硬规则）：
> - 每条论断附 `相对路径:行号`。
> - **事实以脚本代码为准**；SKILL.md 与脚本注释可能 stale，凡两者冲突一律以代码为
>   准并单列到 §附录 D「文档漂移」。
> - 只有文档支撑、代码未证实的结论标「注释云云，代码未证实」。
> - 无法判定的写 `待确认`。
>
> 本文**不修改任何代码**，只读。

---

## 0. 总览：skill 是什么，谁调用它

### 0.1 skill 的物理形态

一个 skill = 一个目录 `.github/skills/<name>/`，至少含 `SKILL.md`；若它需要可执行逻辑，
再含 `scripts/*.py`。

```
.github/skills/<name>/
├── SKILL.md          # frontmatter(name/description/argument-hint/user-invocable) + 正文
├── scripts/*.py      # 可选：该 skill 的可执行部分
└── reference/        # 可选：模板（见 ALCorpora/skills/onboard-project/reference/）
```

`SKILL.md` 的 frontmatter 五键（`.github/skills/edd-loop/SKILL.md:1-6`）：
`name` / `description` / `argument-hint` / `user-invocable`。`user-invocable: true`
表示人工可直接调用（编成一个斜杠命令）。

### 0.2 skill 的三种调用方式（这是理解全篇的钥匙）

**一个 skill 不是"被某个东西统一调用的"。** 实测有三条互不相同的通路：

| 通路 | 机制 | 依据 | 例子 |
|---|---|---|---|
| **A. config.json prompt 模板 → agent** | `config.json["prompt"][<key>]` 是一段中文任务书；脚本 `_load_prompt()` 读出、`.format(...)` 填空后交给 `agent_runner.run_agent()` 执行 | `scripts_v2/edd/tdd.py:24-38`；`scripts_v2/edd/fix.py:21-43` | `tdd`、`error_to_test`、`error_to_test_baseline` |
| **B. 脚本内联 SKILL.md 到 prompt** | 脚本 `read_text()` 读某个 `SKILL.md`，把全文拼进 agent prompt | `scripts_v2/edd/modules/tdd_mods.py:281-302` | `repair-test-case` |
| **C. 纯人工 / 独立 CLI** | 人按 SKILL.md 手敲脚本 | `.github/skills/bisect-seed/SKILL.md:5`（`user-invocable`） | bisect-seed/promote、timebench、full-cpp-sweep、grill-me |

**必须记住的实测结论**：`config.json["prompt"]` 里**定义了但没有任何脚本消费**的模板
存在。全库只有两处 `_load_prompt()` 调用点（`scripts_v2/edd/tdd.py:36`、
`scripts_v2/edd/fix.py:43`），它们只读 `tdd` / `error_to_test` / `error_to_test_baseline`
三个键；`commit_fix`（`config.json:133-139`）与 `commit_gap`（`config.json:140-147`）
**无脚本消费者**（子代理全库 grep 亦确认）。它们是给 agent 看的散文契约，不是脚本驱动。
→ 详见 §附录 D.1。

### 0.3 三层归属（PDD / EDD / TDD）

| 层 | 官方叙述 | skill |
|---|---|---|
| **PDD** — project-driven | 把真实 Fortran 项目当作语料与需求来源 | `fetch-benchmark-project`、`onboard-project`（均在 `ALCorpora/skills/`） |
| **EDD** — error-driven | 从真实项目提取 f2c 引入的错误为最小复现 | `edd-loop`、`edd-error-to-test`、`f2c-error-to-test`、`full-cpp-build-sweep`、`f2c-perf-repro`、`bisect-seed`、`bisect-promote`、`mystran-timebench` |
| **TDD** — test-driven | 用案例驱动转译器自身开发 | `alforce-tdd`、`convert`(准备)、`commit-fix`、`commit-gap`、`repair-test-case` |
| **跨层 / 无层** | 规范或人工工具 | `code-review`、`grill-me`、`f2c-siege`(edd-loop 的旧副本) |

三层的主链路（AGENTS.md 的叙述）：真实项目 →(PDD 归一为 build+verification 协议)→
EDD 在项目上转换并隔离错误 →(最小复现)→ TDD 从案例开发 `src/`。

### 0.4 全局不变量（几乎所有 skill 都复述同一段约束）

1. **临时文件约束**：临时脚本/日志/中间产物**只允许**写入被 `.gitignore` 覆盖的目录
   （`/tmp/opencode`、`build_*/`、`tests/cache/` 等）。这句话在**每个** SKILL.md 结尾
   逐字重复，例如 `.github/skills/edd-loop/SKILL.md:140-142`、
   `.github/skills/grill-me/SKILL.md:12-14`。
2. **commit 消息必须英文**（AGENTS.md §11；`commit-fix`/`commit-gap`/`repair-test-case`
   各自重申）。
3. **one commit, one layer**：一个提交绝不混 `tests/` 与 `src/`
   （`scripts_v2/edd/modules/error_to_test_mods.py:331-347` 的 `gap:` 提交、
   `scripts_v2/edd/tdd.py:92` 的 `fix:` 提交）。
4. **`f2c_state.json` 只由 `edd_loop.py` 写**（AGENTS.md；`scripts_v2/edd/state.py`
   是唯一 I/O 实现，`state_path` 由 `EddContext` 持有，`scripts_v2/edd/context.py:35`）。

### 0.5 skill 调用关系图

```
                         ┌──────────────────────────────────────────────┐
  ALCorpora (PDD)        │  fetch-benchmark-project ──→ onboard-project │
                         │        (下载语料)            (采协议+验证计划) │
                         └───────────────────┬──────────────────────────┘
                                             │ 产出 protocol.json / verification_plan.json
                                             ▼
  ┌─────────────────────────  edd-loop  (scripts_v2/edd_loop.py)  ─────────────────────┐
  │  setup → 参考构建 → resolve_plan → 转候选 → 载状态                                    │
  │  loop{ baseline 或 单 stem: 选 → WIP → build+bench → 分类 → PASS/FAIL }              │
  │        --fix 且 FAIL 时 ↓                                                            │
  │     ┌──────────────── fix_flow (error_to_test_mods.py:480) ─────────────────┐        │
  │     │ et_agent  ──[prompt.error_to_test]──→ (edd-error-to-test 技能)         │        │
  │     │   → et_verify_a/collect/structure/fortran_safe/fails → et_commit        │        │
  │     │   → et_tdd  ── subprocess ──→ tdd_loop.py                              │        │
  │     └────────────────────────────────────────────────────────────────────────┘        │
  └──────────────────────────────────────────────────────────────────────────────────────┘
                                             │
  ┌──────── tdd_loop.py  (TDD_FLOW, tdd_mods.py:498) ────────┐
  │ 每轮取 todo_v2.yml 首个可派发 open 条目:                   │
  │   agent_tdd_task ──[prompt.tdd]──→ (alforce-tdd 技能)      │
  │   → check_report_contract (tdd_log/<id>_report.json)      │
  │   → check_git_guard → verify_regression → full → commit    │
  │   need_help 时 ──内联 SKILL.md──→ (repair-test-case 技能)  │
  └───────────────────────────────────────────────────────────┘
                                             │
  find_bad_apples.py (bisect_flow)  ── 同样调用 fix_flow ──────┘
  full_cpp_sweep.py               ── 同样调用 fix_flow (baseline 形态)

  bisect-seed ──→ (f2c_state.json → bisect_ckpt.json) ──→ find_bad_apples --resume
  bisect-promote ──→ (bisect_ckpt.json → f2c_state.json)      ← 二者互逆
  mystran-timebench ── 独立计时门（不触碰状态文件）
  convert ── 初始批量转换（edd-loop 的前置）
```

---

## 1. `edd-loop` — EDD 外层循环（逐个 stem 增量替换）

| 项 | 内容 |
|---|---|
| 名称 | `edd-loop`（`.github/skills/edd-loop/SKILL.md:2`） |
| 一句话职责 | 在真实项目上 1-by-1 把 Fortran 换成 C++，每个替换跑 build+benchmark 验证后才前进（`SKILL.md:19-21`） |
| 层 | EDD（外层/生产驱动） |
| 被谁调用 | **人工**：`python3 scripts_v2/edd_loop.py resume -c <cfg> -a edd`（`SKILL.md:52-58`）。引擎本身是 `scripts_v2/edd_loop.py`（`SKILL.md:20-21`） |
| 驱动脚本 | `scripts_v2/edd_loop.py`（118 行）+ `scripts_v2/edd/` 包 |

### 1.1 CLI（`scripts_v2/edd_loop.py:42-76`）

**第一个位置参数 `start` 是子命令**（不是 flag），布尔标志在解析后派生
（`edd_loop.py:79-83`）：

| 位置参数 | 含义 | 派生的内部标志 |
|---|---|---|
| `resume` | 从保存的 `f2c_state` 继续 | `args.resume` |
| `reset` | 所有 stem → TODO，从头转 | `args.reset` |
| `retry` | 非 PASS 的 stem → TODO 再继续 | `args.retry` |
| `allcpp` | 所有 stem 视为 PASS，整树当 C++ 构建+基准 | `args.all_cpp` |

选项（`edd_loop.py:44-75`）：

| 选项 | 类型/默认 | 含义 |
|---|---|---|
| `-c/--config PATH` | 默认 `f2c_nastran95.json`（`edd_loop.py:44`） | 语料 config |
| `--fresh` | store_true | 启动前 `shutil.rmtree(target_dir)`（`edd_loop.py:46,100-104`） |
| `-k/--keep-going` | store_true | 失败后继续（`edd_loop.py:58`） |
| `--fix` | store_true | FAIL/DIFF/TIMEOUT 时自动修复单 stem（`edd_loop.py:60-63`） |
| `--agent` | choices=`list_agent_names()`，默认第一个（`edd_loop.py:64-66`） | agent profile 名 |
| `-i/--incremental` | store_true | 保留 `.o`（`edd_loop.py:67`） |
| `-s/--strategy` | `clean\|overwrite\|rotate`，默认 `overwrite`（`edd_loop.py:69-71`） | 构建策略 |
| `-m/--mode` | `debug\|release`，默认 `debug`（`edd_loop.py:72-73`） | 构建模式 |
| `--advance N` | int，默认 None（`edd_loop.py:74-75`） | 处理 N 个 stem（-1 不限） |

> **注意**：SKILL.md 的 flag 表列了 `-j/--jobs N`（`.github/skills/edd-loop/SKILL.md:69`），
> 但**代码里没有 `--jobs`**：并行度恒定 `args.jobs = runner._resolve_jobs(None)`
> （`edd_loop.py:93`），策略是"全部逻辑核"。→ §附录 D.3。

### 1.2 输入契约

- **config JSON**（`f2c_<corpus>.json`）：`target_dir` / `protocol` / `tree_root` /
  `binary_name` / `driver_pair` / `cpp_root` / `runtime_include` / `policy_flags` /
  `include_dirs` / `fc` / `pipeline_args` / `origin_instance`
  （实测 `f2c_mystran.json` 全键；解析见 `scripts_v2/edd/config.py:65-131`）。
- config 以 **`resolve_plan_now=False`** 载入（`edd_loop.py:89`）：因为某些语料（LAPACK）
  的 plan 要从**参考构建**产出的 compile database 解析，解析推迟到 `edd_resolve_plan`
  模块，在 build 与 convert 之间（`scripts_v2/edd/modules/edd_mods.py:170-195`）。
- `config.json["edd"]` 调参（`scripts_v2/edd/config.py:32-61`）：
  `retry_reset_states`、`fix_trigger_states`、`max_fix_attempts`、`max_verify_retries`。
  实测值：`max_fix_attempts=100`、`max_verify_retries=3`、`agent_timeout_min=120`
  （`config.json` `edd` 段）。
- STEP 环境变量：`EDD_ELAPSED`（父进程把已耗时传给子 tdd 进程，`scripts_v2/edd/fix.py:82-83`）。

### 1.3 输出契约

- **`<target_dir>/f2c_state.json`**：`{stem_status: {key: state}, updated}`，
  由 `scripts_v2/edd/state.py:121-128` 唯一写出；`save_state` 有 tripwire，写入值必须是
  `StemState` 成员或字符串值（`state.py:124-125`）。
- `<target_dir>/curr/`、`latest/`（rotate 策略下 PASS 后拷贝，`edd_mods.py:555-556`）、
  `cpp_candidates/`、`f2c_log/`（每 stem 一个 log，`scripts_v2/edd/build.py:159-166`）、
  `edd_loop.log`（`edd_loop.py:95`）。
- 退出码：`ABORT` → `sys.exit(1)`；正常跑完 → `sys.exit(0)`（`edd_loop.py:110-114`）。

### 1.4 流程（`EDD_FLOW`，`scripts_v2/edd/modules/edd_mods.py:635-674`）

模块化的 flow（`scripts_v2/edd/mod.py` 定义 `NEXT/ABORT/EXIT/RETRY` 信号与
`Loop`/`Branch` 节点）：

```
edd_git_critical          # 脏 src//tests/ 的守卫（见 1.5）
edd_prepare               # 清 f2c_log/、按需 purge 陈旧 build_test_v2_*
edd_setup_sources         # 缺源时跑 setup_script（run_setup_if_needed）
edd_ensure_origin         # 先建纯 Fortran 参考（origin）
edd_resolve_plan          # 参考构建产出 compile database 后才解析 plan
edd_ensure_candidates     # reconcile.ensure_current：缺/陈旧则跑 f2c pipeline
edd_load_state            # 读 f2c_state + 剪掉不属于本语料的 stem + 建依赖索引 + 排程
loop:
  branch(is_baseline):
    baseline → bl_setup → bl_build_bench → bl_classify → bl_apply
    stem     → stem_select → stem_mark_wip → stem_reconcile_setup
               → stem_build_bench → stem_classify
               → branch(stem_result): pass→stem_apply_pass / fail→stem_apply_fail
               → stem_exit_check
edd_summary
```

关键判据：

- **baseline 判定**：`EddContext.is_baseline()` = "没有任何 stem 处于 WIP"
  （`scripts_v2/edd/context.py:91-92`）。
- **stem 选择**：`decision.select_next_stem()`（`scripts_v2/edd/decision.py:33-42`）——
  TODO/WIP 优先，BUILD_FAIL 仅作 fallback；`F2C_FAIL` 永不被自动重试
  （`decision.py:20-22`）；有依赖时 MODULE producer 要等消费者全 PASS
  （`producer_ready`，`decision.py:24`）。
- **状态机**（`scripts_v2/edd/state.py:15-47`）：`PASS/WIP/TODO/BUILD_FAIL/DIFF/TIMEOUT/SLOW/CRASHED/F2C_FAIL`；
  `ALL_FAILS` 是 6 个失败态（`state.py:46-47`）。
- **分类**：`decision.classify(build_ok, fail_details, bc)`（`decision.py:45-54`）——
  构建失败→`BUILD_FAIL`，有 fail_details→按 tag 解析，否则 PASS。
- **baseline 失败不是自动修复目标**：`bl_apply` 非 PASS 直接 ABORT
  （`edd_mods.py:344-355`）；全 C++ 构建修复另有 `full_cpp_sweep.py`。

### 1.5 禁止做什么（守卫有代码佐证）

| 禁止 | 佐证 |
|---|---|
| **绝不修改 `src/`** | `.github/skills/edd-loop/SKILL.md:10-17`。代码侧：`edd_git_critical` 只在 `--fix`（会写树的运行）且关键路径脏时 ABORT；只读运行仅告警（`edd_mods.py:107-146`） |
| 只允许写 `tests/`、项目 config JSON、`f2c_state.json` | `SKILL.md:13-17` |
| 一个 `--fix` 调用不得在同一提交里混测试创建与 `src/` 修改 | `SKILL.md:118-119`；由 `error_to_test_mods` 的 `et_commit`(tests) 与 `tdd.commit_src`(src) 分层实现 |
| 临时文件只写 `.gitignore` 覆盖目录 | `SKILL.md:140-142` |

### 1.6 与其它 skill 的关系（三技能交接）

```
edd-loop(遇 FAIL) → f2c-error-to-test(隔离最小案例) → alforce-tdd(修 src/) → edd-loop(resume 复验)
```
（`SKILL.md:88-128`）。要点：**agent 不得自己 git commit**——`et_collect_tests` 只收集
**未跟踪**文件，agent 提交过的测试会变成已跟踪、收集不到，循环永久重试
（`SKILL.md:112-118`；代码：`scripts_v2/edd/modules/error_to_test_mods.py:237-258`）。

---

## 2. `edd-error-to-test` — EDD 阶段一：从失败 stem 提炼最小复现

| 项 | 内容 |
|---|---|
| 名称 | `edd-error-to-test`（`.github/skills/edd-error-to-test/SKILL.md:2`）；`user-invocable: true`（`:5`） |
| 一句话职责 | edd_loop `--fix` 的**阶段 1**：定位是哪个 `.f`→`.cpp` 转换导致失败，产出 `tests/` 下一个最小测试案例（`SKILL.md:3`） |
| 层 | EDD（gaps 提取桥） |
| 被谁调用 | `config.json["prompt"]["error_to_test"]` / `["error_to_test_baseline"]`，由 `et_agent` 经 `et_task_prompt()` 组装（`scripts_v2/edd/fix.py:29-43`、`scripts_v2/edd/modules/error_to_test_mods.py:113-145`） |
| 附带脚本 | `.github/skills/edd-error-to-test/scripts/isolate_stem_check.py`（325 行） |

### 2.1 输入契约（prompt 占位符）

`error_to_test` 模板（`config.json` `prompt.error_to_test`）的占位符与填充点
（`scripts_v2/edd/fix.py:40-43`）：

| 占位符 | 含义 | 填充 |
|---|---|---|
| `{stem}` | 失败 stem | `ctx.stem`（`error_to_test_mods.py:120`） |
| `{subdir}` | 子目录 | `ctx.key.split('/', 1)[0]`（`:121`） |
| `{src_file}` | stem 对应 Fortran 源 | `_find_src_file(cfg, stem)`（`fix.py:46-67`） |
| `{fail_summary}` | 失败摘要，截断 200 字符 | `ctx.fail_summary[:200]`（`:120`） |
| `{build_log}` | 构建日志路径 | `ctx.log_path`（`:121`） |

`baseline=True` 时改用 `error_to_test_baseline` 模板（只用 `{fail_summary}`/`{build_log}`，
`fix.py:37-42`）。

重试后缀：第 2 次及以后（且非 baseline）会在 prompt 前加"前面的案例已被弃用"提示
（`error_to_test_mods.py:128-131`）。

### 2.2 输出契约

- **只允许在 `tests/` 下新增**；agent **不得**执行任何 git 写操作
  （`SKILL.md:542-546`；约束全文见 `config.json` `error_to_test` 模板"约束"段）。
- 格式阶梯（`scripts_v2/edd/gap.py:5-15`、`classify_gap_test_path` `gap.py:47-78`）：

| 格式 | 位置 | 验证方式 |
|---|---|---|
| `unit` | `tests/unit/test_gap_<cause>.py` | pytest 必须 FAIL（`verify.verify_unit_test_fails`，`scripts_v2/edd/verify.py:75-91`） |
| `codegen_check` | `tests/e2e_codegen_check/gap_<cause>.f` | test.py FAIL（无 Fortran exe） |
| `e2e_single` | `tests/e2e_single/gap_<cause>.f` | test.py FAIL + Fortran 二进制存在 |
| `e2e_multi` | `tests/e2e_multi/gap_<cause>/`（含 `CMakeLists.txt`+`f2c_convert.txt`） | 同上 + 目录结构检查 |

- **前缀固定 `gap_`（unit 为 `test_gap_`）**，前缀后的名字由 agent 按错误原因取，
  **禁止用 stem 作名字**（`SKILL.md:462-465`；脚本只认前缀，`error_to_test_mods.py:30-46`）。
- 提交由**脚本**做：`et_commit`（`error_to_test_mods.py:330-374`），消息
  `gap: <cause with '_' → ' '>`（`gap_commit_message`，`:41-51`），作者 `{user}/{agent}`（`:343`）。
- 同时在 `todo_v2.yml` 注册一条 `open` 条目，`kind=first_fmt`、`stem`、`fail_type`
  （`:361-367`）。

### 2.3 合法案例的"5 项标准"

`SKILL.md:552-568` 是 7 行表；模板与正文引用的核心是 1–5（`SKILL.md:569`）：

1. Fortran 在**全部 4 套配置**（gfortran/ifort × i4/i8）下编译运行、exit 0、自检 PASS、
   **stderr 为空**。
2. 输出含自检。
3. `python3 scripts_v2/test.py run --filter <name>` 显示 FAIL 或 DIFF。
4. 独立单文件 `PROGRAM`，或带 `CMakeLists.txt` 的目录。
5. 头部有溯源注释（标识原始源文件与失败模式）。
（6 = 由脚本提交；7 = 写根因注释。）

### 2.4 提取策略（逐级，`SKILL.md:591-657`）

精简源 → 若 PASS 则补回再精简 → 跨文件依赖改 `e2e_multi` → 整文件搬入 `e2e_single`
（跨文件 call 换 `continue`，包 `PROGRAM`）→ 仍 PASS 则多文件含依赖 stem →
仍 PASS 则 `/tmp` 隔离环境（复制 `f2c_state.json` + `edd_loop.py resume`）。
核心原则："ANY test case is better than NO test case"（`SKILL.md:656-657`）。

### 2.5 脚本 `isolate_stem_check.py` 契约

模块 docstring（`isolate_stem_check.py:2-35`）：判定失败 deck 是**单一 stem 的 .cpp** 引起
还是背景回归。做法：只把目标 stem（若是 MODULE producer 则含其**传递消费者闭包**）转
C++，跑失败 deck 对 golden baseline。

CLI（`isolate_stem_check.py:264-283`）：

| flag | 短 | 必填 | 默认 | 含义 |
|---|---|---|---|---|
| `--stem` | — | **是** | — | 保持 C++ 的 stem（`EMG4/MITC4.f90`） |
| `--config` | `-c` | 否 | `f2c_mystran.json` | 项目 config |
| `--build-dir` | `-b` | 否 | `<target>/isolate_<stem>` | 隔离开的构建目录 |
| `--baseline` | — | 否 | `<target>/origin_release` | golden 目录 |
| `--deck-dir` | `-d` | 否 | None（全跑） | 只跑该子目录下 deck |
| `--jobs` | `-j` | 否 | `24`（int） | 并行构建 |
| `--keep` | — | 否 | False | 成功时保留临时 state/构建目录 |

退出码：`2`=stem 不在 `f2c_state.json`（`:200-203`）；`3`=构建失败（`:232-247`）；
`4`=找不到二进制（`:249-259`）；否则透传 `python3 -m alcorpora.verify.cli` 的返回码
（`:312-321`）。

写文件：`build_dir/_isolate_f2c_state.json`（临时副本，真实 state 从不写，
`:211-219`）；构建失败且有可识别缺特性时写 `build_dir/_isolate_failure.json`
（`:238-241`）。**真实 `f2c_state.json` 永不被触碰**（docstring `:190-193`）。

> **注意（文档漂移）**：SKILL.md 说基准走 `scripts_v2.edd.bench_cli`（`SKILL.md:170-175`），
> 但**代码调用的是 `python3 -m alcorpora.verify.cli`**（`isolate_stem_check.py:312-314`）。
> 以代码为准。→ §附录 D.5。

### 2.6 执行它的 flow（`fix_flow`，`scripts_v2/edd/modules/error_to_test_mods.py:480-508`）

```
et_ctx_prepare
loop(cond=not_et_done, max_iter=ctx.tuning.max_verify_retries):
    et_agent → et_verify_a → et_collect_tests → et_verify_structure
             → et_verify_fortran_safe → et_verify_fails → et_commit
et_check_extracted → et_tdd → et_verify_tdd → edd_reconvert → stem_keep_wip
```

守卫（全在脚本，不在 agent）：

| 模块 | 作用 | 行 |
|---|---|---|
| `et_verify_a` | agent 不得改**已跟踪** tests/、不得改 `src/`、不得改语料源/构建树；若 agent 自己 commit 了 HEAD（非脚本作者）则 `git_reset_mixed` 退回 | `:147-233` |
| `et_collect_tests` | **只收集未跟踪**的 tests/ 新文件 | `:236-258` |
| `et_verify_structure` | `e2e_multi` 必须有 `CMakeLists.txt`+`f2c_convert.txt` | `:260-274` |
| `et_verify_fortran_safe` | 硬守卫：`.f` 中不得含 `/*` 字节（`gfortran -cpp` 会当成未闭合注释） | `:277-298`（常量 `:64`） |
| `et_verify_fails` | 每个案例必须在 alforce 上 FAIL、Fortran 参照可跑 | `:301-327` |

---

## 3. `f2c-error-to-test` — 通用（非 edd-loop 绑定）差距提取

| 项 | 内容 |
|---|---|
| 名称 | `f2c-error-to-test`（`.github/skills/f2c-error-to-test/SKILL.md:2`）；`user-invocable: true`（`:5`） |
| 一句话职责 | 从任意 Fortran 源文件提炼最小失败案例（不限 edd loop）——**通用祖先版** |
| 层 | EDD |
| 被谁调用 | **无 `config.json` 模板、无脚本消费者**；由人工/agent 带文件路径调用（`argument-hint:4`） |

### 3.1 与 `edd-error-to-test` 的关系

二者**不是重复实现**，而是"通用版 vs 流程绑定特化版"：

- `edd-error-to-test` 明确**引用**它作为标准来源："遵循与 `f2c-error-to-test` 相同的
  **有效性标准**"（`edd-error-to-test/SKILL.md:446`）、"命令模板见
  `f2c-error-to-test` 的 4-Config Fortran Baseline"（`:527`）、"格式由
  `f2c-error-to-test` 的阶梯决定"（`:554`）。
- `config.json` 从不引用 `f2c-error-to-test`；所有 `error_to_test*` 模板文本写"使用
  edd-error-to-test skill"。
- 内容冻结于 2026-07-08，而 `edd-error-to-test` 创建于 2026-08-07（子代理 git 考证）。

### 3.2 契约要点

- 输出：`tests/` 下**能表达该失败的最便宜格式**的案例（`SKILL.md:22-27`）。
- 格式阶梯（最便宜优先，`SKILL.md:31-36`）：unit → codegen_check → e2e_single →
  e2e_multi；只在上层格式无法表达时下降（`:38-44`）。
- 构建 flag 标记：`C NEEDS_FNO_AUTOMATIC` / `C NEEDS_NO_PREPROCESS` /
  `C NEEDS_FIXED_FORMAT` / `C NEEDS_NO_IMPLICIT_SAVE`（`:54-62`）。
- `-fno-automatic` 陷阱：`verify_gap.sh` 对参照用全局 `-fno-automatic`，套件 `FORT_BASE`
  不用（`:63-86`）——检测法=带/不带各编一次比输出。
- 验证规则：`verify_gap.sh` 只作诊断，最终 FAIL 判定必须走
  `python3 scripts_v2/test.py run --filter <name>`（`:88-99`）。
- **禁止**"只转生产者、不转消费者"的 gap：`f2c_convert.txt` 不得只写一个 MODULE
  producer 而 consumer 留 Fortran（`:332-346`）。
- `.mod` 污染守卫：用 `-J <临时目录>`，绝不提交 `.mod`（`:348-368`）。

> **漂移**：正文路径 `tests/codegen_check/`（`:34`）与 `config.json`/新 skill 的
> `tests/e2e_codegen_check/`（`config.json` `error_to_test` 模板）两种拼写并存。→ §附录 D.4。

---

## 4. `convert` — 初始批量 Fortran→C++ 转换（edd-loop 前置）

| 项 | 内容 |
|---|---|
| 名称 | `convert`（`.github/skills/convert/SKILL.md:2`）；`user-invocable: true` |
| 一句话职责 | 读项目 JSON config，扫源，生成 `f2c_state.json`，跑 alforce pipeline（`SKILL.md:3`） |
| 层 | 准备（PDD 风味，批量转换驱动；不属 EDD/TDD 循环） |
| 被谁调用 | **人工**（`SKILL.md:32-40`）；无 config 模板、无脚本引用 |

### 4.1 CLI（`convert_project.py:416-437`）

| flag | 短 | 类型/默认 | 必填 | 含义 |
|---|---|---|---|---|
| `--project` | `-p` | str | **是** | 项目 config（如 `f2c_nastran95.json`） |
| `--jobs` | `-j` | int=1 | 否 | 并行度（**实测未被消费，见下**） |
| `--init` | — | store_true | 否 | 生成全新 `f2c_state.json`（全 TODO） |
| `--resume` | `-r` | store_true | 否 | 合并已有 state（保 PASS/WIP） |
| `--no-state` | — | store_true | 否 | 不生成 state（只转换） |
| `--force` | `-f` | store_true | 否 | 即使有 `_pipeline_done` 也重跑 |
| `--target` | `-t` | append，默认 `[]` | 否 | `subdir/stem`，可重复 |
| `--timeout` | — | int=1800 | 否 | pipeline 超时秒 |

> **缺陷（实测）**：`--jobs` 被解析（`:422`）但**全文件无消费者**（未追加到 pipeline argv）；
> `from src.compile_commands import parse_compile_commands`（`:41`）是未用 import。→ §附录 D.6。

### 4.2 外部调用（subprocess argv，`convert_project.py:275-294`）

```
[sys.executable, <scripts_v2/run_pipeline.py>,
 '--to-step','transpile','--fc',cfg['fc'],'--output-dir',str(output_dir),'--force']
 + [--include-dir <inc> ...]              # cfg['include_dirs']  :282-283
 + [cfg['pipeline_args'] 展开]             #                      :284-285
 + ['--compile-commands', cfg['compile_commands']]  # 若设        :286-287
 + [--tree-root <root> ...]               # cfg['tree_roots']     :292-293
 + [<每个源文件>]                          #                       :294
```

### 4.3 输出

`cpp_candidates/`（`--force` 先 rmtree，`:506-508`）、`f2c_state.json`
（`{stem_status, updated}`，键 `"subdir/stem.ext"`，`:210,228-231`）、`pipeline.log`
（头含 `# command:`、尾含 `# return code:`，`:296-305`）、`f2c_log/pipeline_failed.txt`
（`:389-395`）、`f2c_log/fallback_files.txt`（`:398-407`）、`cpp_candidates/_pipeline_done`
哨兵（`:500,513`）。状态值：`TODO`/`PASS`/`WIP`（resume 保留）/`F2C_FAIL`（pipeline 失败键）。

### 4.4 输入契约

`load_project_config`（`:105-152`）：config 必须存在（否则 exit 1）；**必须含
`protocol` 键**（否则 exit 1，`:128-133`）；`protocol`/`include_dirs` 按 config 目录解析；
调 `resolve_plan(cfg, project_dir)`（`:147-148`）；`cfg['compile_commands'] = cfg['protocol']`
（`:151`）。

> **漂移**：SKILL.md 文档的 config 格式是 `source_dirs`（`SKILL.md:19-26`），但代码已
> 改为要求 `protocol`，`source_dirs`/`compile_commands` 被显式说明为已移除
> （`:112-119`）。SKILL.md 亦漏列 `--jobs/-j` 与 `--timeout`。→ §附录 D.7。

---

## 5. `alforce-tdd` — TDD 内层循环（唯一有权改 `src/` 的 skill）

| 项 | 内容 |
|---|---|
| 名称 | `alforce-tdd`（`.github/skills/alforce-tdd/SKILL.md:2`）；`user-invocable: true`（`:5`） |
| 一句话职责 | 从 `tests/` 取失败案例，调 agent 修 `src/`，跑全量回归（`SKILL.md:3`） |
| 层 | TDD |
| 被谁调用 | `config.json["prompt"]["tdd"]`（`config.json` `prompt.tdd`），由 `build_task()` 组装（`scripts_v2/edd/tdd.py:31-38`）；循环进程 `scripts_v2/tdd_loop.py` |
| 驱动脚本 | `scripts_v2/tdd_loop.py`（96 行）+ `scripts_v2/edd/modules/tdd_mods.py`（529 行） |

### 5.1 别名/范围声明（引用原文）

- `SKILL.md:10-12`："🔧 This is the only skill authorized to modify `src/`."，且"每个改动
  必须由 `tests/` 下一个已提交的失败案例驱动"，"no speculative fixes"。
- `SKILL.md:74`："**alforce-tdd only modifies `src/` and only accepts input from `tests/`.**"
- 输入来源限制："Do not accept problems directly from edd loop."（`SKILL.md:85`）。

### 5.2 输入契约

- **prompt 占位符**（`config.json` `prompt.tdd`；填充 `scripts_v2/edd/tdd.py:31-38`）：

| 占位符 | 含义 | 值 |
|---|---|---|
| `{first_todo}` | 本次要修的条目 | `f"{entry.id} [{entry.fail_type}: {', '.join(entry.configs)}]"` 或仅 `entry.id`（`tdd.py:34-35`） |
| `{entry_id}` | 条目 ID（报告文件名与 JSON `id` 必须逐字一致，含 `test_/gap_` 前缀） | `entry.id`（`tdd.py:38`） |

- 读 `todo_v2.yml`（`PROJECT_ROOT / 'todo_v2.yml'`，`tdd_loop.py:56,65`）、
  `config.json`、`tdd_log/<id>_report.json`（`report.py:18-48`）。

### 5.3 输出契约

**报告 JSON**：`tdd_log/{entry_id}_report.json`，schema（`config.json` `prompt.tdd`
"报告契约"段；校验 `scripts_v2/edd/report.py:109-185`）：

```json
{"schema_version": 1, "id": "<entry_id>",
 "conclusion": "fixed | not_fixed | need_help",
 "root_cause": "（必填）",
 "files_changed": ["src/...", ...],
 "verification": [{"command": "...", "result": "pass | fail", "note": "..."}]}
```

校验规则（`report.py`）：`schema_version==1`（`:120`）；`id` 等于条目 id 或以其结尾
（unit 条目允许去 `test_` 前缀，`:123-133`）；`conclusion ∈ CONCLUSIONS`
（`('fixed','not_fixed','need_help')`，`:13,135-137`）；`files_changed` 非空、每项须在
`src/` 下——**例外**：`need_help`（描述性）与"新增未跟踪 gap 变体"
（`_is_new_variant_test`，`:81-106,139-170`）；`verification` 非空且每项有
`command`、`result∈('pass','fail')`（`:172-181`）；`root_cause` 必填（`:183-184`）。

报告**用后即删**（`report_mod.remove_report`，`tdd_mods.py:271,462`）。

**提交**（全部脚本侧，agent 禁做）：

| 提交 | 消息 | 内容 | 行 |
|---|---|---|---|
| `fix:` | `fix: {entry.id} — {entry.fail_type}` | 仅 `src/`（且仅报告 `files_changed` 里声明的） | `scripts_v2/edd/tdd.py:92-93` |
| `gap:` | `gap: {entry.id} — discriminating variant` | fixer 新增的未跟踪 `tests/` 变体 | `tdd_mods.py:485-487` |

作者均 `f"{user}/{agent_name}"`（`tdd_mods.py:455-457`）。

### 5.4 CLI（`scripts_v2/tdd_loop.py:37-50`）

| flag | 类型/默认 | 含义 |
|---|---|---|
| `--agent` | str，None | agent profile（默认 config.json 第一个） |
| `--max-iterations` | int=100 | 全局循环上限（防死循环；**只限条目数，不限单条目尝试次数**） |
| `--entry ID` | str，None | 只处理指定条目（focus 模式） |
| `--commit ID` | str，None | 人工补录提交（校验报告+条目 done 后提交 `src/`） |
| `--reopen ID` | str，None | 把 skip 条目重开为 open |

> 文档字符串写了 `[-j N]`（`:15`），但 parser **未定义 `-j/--jobs`**；`verify_regression`
> 用 `getattr(ctx.args,'jobs',16)`（`tdd_mods.py:432,444`）。→ §附录 D.8。

退出码：`main` 返回 `0` 当且仅当 flow 信号 ≠ `ABORT`，否则 `1`（`:92`）；`--reopen`
失败 `2`（`:62`）；`--commit` → `commit_entry`：`0`/`2`（契约或状态违规）/`1`（提交失败）
（`scripts_v2/edd/tdd.py:132,137,142`）。

### 5.5 流程（`tdd_flow`，`scripts_v2/edd/modules/tdd_mods.py:498-529`）

```
todo_parse
loop(cond=has_open_entry, max_iter=args.max_iterations):
    todo_next_entry
    agent_tdd_task              # 组装 prompt.tdd，跑 agent，记 head_before
    check_report_contract
    check_git_guard
    branch(entry_kind): unit→unit_pytest / default→verify_regression
    verify_full_regression
    commit_src
    commit_gap_variant
```

- **唯一结束条件**：`todo_v2.yml` 无**可派发**的 open 条目（`has_open_entry` 每轮重读，
  `tdd_mods.py:82-90`）。
- `_dispatchable_open`（`:23-74`）跳过：`FORTRAN_BUILD_FAIL`（`:61`）、其所有失败 config
  的编译器黑名单都收录的测试（`:69-72`）、测试已不存在的陈旧条目（`:62-63`）；
  `kind=='requirement'` 直接 EXIT 并 WARN（`:129-132`）。
- 失败→`_retry_reopen` 强制条目回 `open` 再 RETRY（`:172-187`）。

### 5.6 禁止做什么（守卫有代码）

| 禁止 | 佐证 |
|---|---|
| 改 `tests/` 已有文件（防弱化） | `git_guard_check`：modified/deleted tests → error（`scripts_v2/edd/tdd.py:59-61`）；`SKILL.md`/`config.json` 重述 |
| agent 自己 git commit | `git_guard_check`：`git_head != head_before` → "agent made a git commit — forbidden"（`tdd.py:55-56`） |
| 只改 `src/`（必须有 dirty src/） | `tdd.py:62-64` |
| 允许：新增未跟踪测试（判别变体） | `tdd.py:50-52`；由 `commit_gap_variant` 单独提交 |
| 只对单个/部分案例测试，**全量回归由外部做** | `config.json` `prompt.tdd` 第 4 条 |
| `need_help` 时不得改 tests/（那是 repair-test-case 的活） | `tdd_mods.py:272-280` 会 `git checkout` 回滚 fixer 的 tests/ 改动 |

### 5.7 `need_help` → 自动派发 `repair-test-case`

当报告 `conclusion=need_help`（`:217`），flow 分两种处置（`tdd_mods.py:217-334`）：

- **A. src/ 未修**（无 dirty src）：放弃本轮、回滚未提交 src 改动、修基建、RETRY 重来。
- **B. src/ 已修且验证过**（有 dirty src）：先提交该 src 修复（`:257-271`），再修基建，
  本轮内继续验证（return NEXT）。

派发方式：**读 `repair-test-case/SKILL.md` 全文拼进第二个 agent prompt**
（`tdd_mods.py:281-302`）——这是 §0.2 通路 B。

---

## 6. `repair-test-case` — 修坏掉的 gap 测试基建

| 项 | 内容 |
|---|---|
| 名称 | `repair-test-case`（`.github/skills/repair-test-case/SKILL.md:2`）；`user-invocable: true`（`:5`） |
| 一句话职责 | 修一个"让 TDD fixer 报 `need_help`"的破损 gap 测试案例（只修测试基建）（`SKILL.md:3`） |
| 层 | TDD（测试基建侧） |
| 被谁调用 | **由 TDD 循环自动派发**：`tdd_mods.py:281-302` 读 SKILL.md 内联进 agent prompt |

### 6.1 输入 / 输出

- 输入：单个 `entry_id`（`SKILL.md:30-32`）；读 `todo_v2.yml` 的 `skip:` 段、
  `tdd_log/<entry_id>_report.json` 的 `root_cause`、最新 `tdd_log/tdd_*_<entry_id>.log`、
  测试的 `CMakeLists.txt`、同级测试（`:37-46`）。
- 输出：**一个只含测试的提交**，subject `test: <entry_id> — test-infra fix`（`:61`），
  然后 `python3 scripts_v2/tdd_loop.py --reopen <entry_id>`（`:63`）。

### 6.2 禁止（`SKILL.md:84-95`）

- **只修不弱化**：不得改 `add_test`/`set_tests_properties` 语义、源、`f2c_convert.txt`、
  期望输出（它们是复现意图，不可变）。
- **仍失败门**：修好后若变 PASS，是红了——STOP 并报告用户，**不 reopen**。
- 一个提交一层，不得混 `src/`；**英文提交**；不得 `git push`；不得提交 `.mod`。

---

## 7. `commit-fix` / `commit-gap` — 人工路径的提交 skill

| 项 | `commit-fix` | `commit-gap` |
|---|---|---|
| 名称 | `commit-fix`（`SKILL.md:2`） | `commit-gap`（`SKILL.md:2`） |
| 职责 | 提交已过回归的 TDD 修复（只做 git）（`:3`） | 提交已验证的 gap 测试（只做 git）（`:3`） |
| 层 | TDD | EDD |
| 调用 | `config.json["prompt"]["commit_fix"]`（**无脚本消费者**） | `config.json["prompt"]["commit_gap"]`（**无脚本消费者**） |
| 占位符 | `{stem}`、`{paths}`、`{author}` | `{stem}`、`{paths}`、`{description}`、`{author}` |
| subject | `fix: <stem>`（`:47`） | `gap: <stem>`（`:63`） |
| 门 | 权威门：staged diff 必须含"权威文件"，否则须在 body 解释为何不能改（`:32-42`） | 只有**当前 `src/` 上 FAIL 的测试**才提交，PASS 的一律丢弃（`:18-22,46-48`） |

共同禁止：**只做 git，禁改文件**（`commit-fix:58`）；**不得 stage/commit `paths` 之外**；
**不得 `git push`**；**提交消息必须英文**；不得提交 `.mod`。

> **关键**：`commit-gap/SKILL.md:12-16` 明确说：**在 EDD/TDD 流程内部不要用这个 skill**——
> 流程里由脚本自己提交（`et_commit`、`commit_gap_variant`），"the agent must not run any
> git write command"。本 skill 只用于流程之外的人工/独立提取。

> **实测**：`config.json` 定义了这两个模板，但**没有任何脚本读它们**
> （`_load_prompt` 只被 `tdd.py:36`、`fix.py:43` 调用，只读 `tdd`/`error_to_test*`）。
> → §附录 D.1。

---

## 8. `code-review` — ALForce 代码规范（铁律）唯一源

| 项 | 内容 |
|---|---|
| 名称 | `code-review`（`.github/skills/code-review/SKILL.md:2`）；`user-invocable: true` |
| 一句话职责 | 严格代码审查：单一真源、枚举漂移、静默兜底、跨层违例、非确定性、守卫自指……每条发现三分类 (a)/(b)/(c)（`:3`） |
| 层 | 跨层（不是流水线环节，是**规范**） |
| 被谁调用 | TDD agent 按 `config.json` `prompt.tdd` 第 8 条"完成后调用 code_review skill 做审计"；亦人工 |

### 8.1 输入 / 输出

- 输入：文件或 glob（`argument-hint:4`）；审计范围是**全部项目**，不是上一轮改动面（`:462`）。
- 输出：**散文报告**，无文件/无 JSON/无退出码。每条发现格式（`:469-477`）：
  `### 发现 N`、`- **严重度：** 🔴 阻塞/🟡 警告/🟢 建议`、
  `- **分类：** (a) 守卫失效 / (b) 未建守卫的词汇表 / (c) 语义单点`、
  `- **违规：** 铁律 N`、`- **位置：** file:line ~ line`。报告尾部必须有分类统计
  （`:479-485`）。

### 8.2 禁止（`SKILL.md:499-502`）

- **绝不**输出含真实业务数据、用户 ID、环境名、项目特定值的示例代码。
- 建议抽象只展示接口/协议骨架，占位符用通用名称。
- 临时文件只写 `.gitignore` 覆盖目录。

### 8.3 检测命令（skill 列出的 shell 命令）

纯 grep/AST/pytest 类命令；**唯一定义**是铁律清单（16 条枚举 + 17 静默兜底 + 14 死码 +
3 手拼名字 + 6d ABI 文本前缀 + 2 硬编码运行时串 + 12 KIND×flag 覆盖 …… `:52-375`）。
注意 `:254`："纯 grep 类命令**退出码 1 = 无命中 = 合规**"。

---

## 9. `f2c-perf-repro` — 性能差距的最小复现（与正确性 gap 同构）

| 项 | 内容 |
|---|---|
| 名称 | `f2c-perf-repro`（`.github/skills/f2c-perf-repro/SKILL.md:2`）；`user-invocable: true`（`:5`） |
| 一句话职责 | 把任何"声称的 C++ 效率差"落成 `tests/perf/*.f` 最小复现，**先提交再修**；门是 **C++/Fortran 时间比**而非输出 diff（`:10-13`） |
| 层 | EDD（性能版 gap 提取） |
| 被谁调用 | **人工**（`argument-hint:4`）；无 config 模板、无脚本消费者 |

### 9.1 契约

- 输入：一个超过目标比的 benchmark（默认 1.1x）/ 函数级归因 / 任何性能声明（`:29-34`）。
- 输出：一个**已提交的** `tests/perf/<name>.f`，它 FAIL 时间比门；提交消息
  `perf: add repro <name> (C++/Fortran X.XXx, <mechanism>)`（`:84-86`）。
- 头标记：`C PERF_REPRO:`、`C Origin:`、`C Mechanism:`、`C PERF_RATIO <n>`、
  `C PERF_XFAIL`（`:42-45,104`）。
- Runner 判词：PASS/FAIL/XFAIL/XPASS（`:104-113`）；**非 XFAIL 的 FAIL 或 XPASS 或
  error → 非零退出**（可作 CI 门，`:112-113`）。
- CLI（`scripts_v2/test_perf.py`，`:94-96`）：`--max-ratio <n>`（默认 1.1）、
  `--runs <n>`（默认 5）、位置参数 `[name_filter]`。

### 9.2 禁止

- **每个性能结论必须有已提交的负面复现案例**；无案例的归因一律视为未证实（`:18-21,132-137`）。
- "若不能把差距缩成小案例，你就**没有**找到根因——继续缩"（`:24-26`）。
- 保持输出一致（DIFF=0），否则该案例不可用（`:67-69`）。

> **漂移**：`:119` 引用 `python3 -m scripts_v2.edd.bench_cli build_nastran`，但
> `scripts_v2/edd/bench_cli.py` 在当前工作树**已删除**（git status `D`）。→ §附录 D.9。

---

## 10. `full-cpp-build-sweep` — 全 C++ 构建错误的批量预检

| 项 | 内容 |
|---|---|
| 名称 | `full-cpp-build-sweep`（`.github/skills/full-cpp-build-sweep/SKILL.md:2`）；`user-invocable: true`（`:5`） |
| 一句话职责 | 强制所有 stem 用 C++ 构建，让编译器一次暴露所有编译错误（带 `文件:行:列`），逐个解决（`:10-12`） |
| 层 | EDD（构建错误分流；edd-loop 的"快速全量预检"变体，`:71`） |
| 被谁调用 | **人工**：`python3 scripts_v2/full_cpp_sweep.py ...`（`:27-29`） |
| 驱动脚本 | `scripts_v2/full_cpp_sweep.py`（239 行） |

### 10.1 CLI（`full_cpp_sweep.py:164-184`）

| flag | 类型/默认 | 含义 |
|---|---|---|
| `-c/--config` | 默认 `f2c_nastran95.json` | 项目 config |
| `--all-pass` | store_true | 所有 stem 临时置 PASS（先备份） |
| `--build-dir` | 默认 `<target>/curr` | 独立构建目录 |
| `--benchmark` | store_true | 构建成功后也跑 benchmark；非 PASS 同样进 fix 流程 |
| `--max-iterations` | int=50 | 构建→修复最大轮数 |
| `--agent` | choices=`list_agent_names()` | agent profile |
| `-m/--mode` | `debug\|release`，默认 `debug` | 构建模式 |

### 10.2 输出 / 行为

- `--all-pass` 前先 `shutil.copy2(state → <target>/f2c_state.sweep_backup.json)`
  （`full_cpp_sweep.py:61-71`；常量 `BACKUP_SUFFIX='f2c_state.sweep_backup.json'` `:50`）。
- 主循环 `for i in 1..max_iterations`（`:210-230`）：`_build_and_maybe_benchmark` →
  失败则 `_run_baseline_fix`（走 `fix_flow`，`baseline=True`，虚拟键
  `st.BASELINE_KEY='baseline/baseline'`，`state.py:70`）→ 重建。
- 退出码：干净 → `0`；giveup 或预算耗尽 → `1`（`:221,228,234`）。
- log：`<target>/full_cpp_sweep.log`（`:191`）。

### 10.3 禁止

- **不改生成代码**：`.cpp` 是临时产物，永久修复在 `src/`（`:55-56`）。
- `--all-pass` **会永久覆盖** `f2c_state.json`，事后须恢复备份或 `--reset`（`:49-51`）。
- 只解决"编译不过"；编译通过后的 DIFF/TIMEOUT 走 EDD benchmark 流程（`:62-63`）。

---

## 11. `bisect-seed` / `bisect-promote` — 二分结果与状态表的互逆搬运

这对 skill **不产生任何 git 操作**（无 tag/branch/commit；子代理 grep 确认零命中，
脚本不 import subprocess）。

### 11.1 `bisect-seed` — 种一个 checkpoint

| 项 | 内容 |
|---|---|
| 名称 | `bisect-seed`（`.github/skills/bisect-seed/SKILL.md:2`）；`user-invocable: true`（`:5`） |
| 职责 | 把 `f2c_state.json` 的每-stem 判决种成 `bisect_ckpt.json`，让 `find_bad_apples.py --resume` 直接二分未竟集合（`SKILL.md:8-11`） |
| 脚本 | `.github/skills/bisect-seed/scripts/bisect_seed.py`（141 行） |

CLI（`bisect_seed.py:94-102`）：

| flag | 类型/默认 | 含义 |
|---|---|---|
| `--state` | Path=`build_nastran/f2c_state.json` | 源状态文件 |
| `--ckpt` | Path=`build_nastran/bisect_ckpt.json` | 目标 checkpoint |

输出 JSON 键（`bisect_seed.py:121-129`）：`clean`/`suspect`/`bad`（均 sorted）+
`log_seq:0` + `pending:[]` + `cur_converted:[]` + `updated`。映射（`:72-90`）：
`PASS→clean`、`TODO/WIP→suspect`、失败态→`bad`、未知→`suspect`。
退出码：状态文件缺失/无 `stem_status`/空 → `1`（`:104-119`）。

**禁止**：**绝不修改 `f2c_state.json`（只读）**（`SKILL.md:63-64`）。

### 11.2 `bisect-promote` — 把 checkpoint 提升回状态表

| 项 | 内容 |
|---|---|
| 名称 | `bisect-promote`（`.github/skills/bisect-promote/SKILL.md:2`）；`user-invocable: true`（`:5`） |
| 职责 | 把 `bisect_ckpt.json` **覆盖**进 `f2c_state.json`：`clean→PASS`、`bad→F2C_FAIL`、`suspect→TODO`（`SKILL.md:8-11`） |
| 脚本 | `.github/skills/bisect-promote/scripts/bisect_promote.py`（155 行） |

CLI（`bisect_promote.py:67-79`）：

| flag | 默认 | 含义 |
|---|---|---|
| `--ckpt` | `build_nastran/bisect_ckpt.json` | 二分 checkpoint |
| `--state` | `build_nastran/f2c_state.json` | 目标（**被覆盖**） |
| `--bad-state` | `'F2C_FAIL'` | 坏 stem 赋的状态 |

额外逻辑：调 `from edd import dependency` / `dependency.build_index(cpp_candidates, ...)`
（`:110-116`）做 **producer 复检**——consumer 未全 PASS 的 producer 从 `clean` **降级**
回 `TODO`（`:122-127`）；并按 `deps.order` 重排（`:132-137`）。
退出码：缺 checkpoint/缺键/集合重叠/依赖分析失败 → `1`。

**禁止**：**覆盖而非合并**，旧 `stem_status` 被丢弃（`SKILL.md:19`）。

---

## 12. `mystran-timebench` — MYSTRAN 计时门与热点诊断

| 项 | 内容 |
|---|---|
| 名称 | `mystran-timebench`（`.github/skills/mystran-timebench/SKILL.md:2`）；**无 `user-invocable` 键** |
| 职责 | 比较纯 Fortran 参照 vs 当前混合构建，产出逐 deck 计时报告 + 工具诊断，判 parity（`SKILL.md:8-14`） |
| 层 | EDD/性能门 |
| 脚本 | `.github/skills/mystran-timebench/scripts/timebench_mystran.py`（1056 行） |

### 12.1 测量协议（关键）

- **两阶段**（`timebench_mystran.py:11-27`）：
  - **Phase A**：每个 deck 单跑 mixed 与 ref（`:196-215`），量 **wall**（`time.monotonic()`）
    与 MYSTRAN 自报 **CPU**（从 `.F06` 用正则 `Total CPU time = <num> seconds`，
    `:70,92-101`）。**不量 cycles/instructions**。
  - **Phase B**：只对 Phase A 判为慢（ref wall ≥ `--min-time`，默认 0.05s）的 deck，
    交错重复 `--repeat`（默认 3）轮；每轮**交替顺序**消除时钟漂移（`:228-229`）；
    报告取该侧 Phase-B 时间的**中位数**（`_median` `:188-193`）。`--quick` 跳过 Phase B。
- **比值**：`total_ratio = mixed_total_wall / fort_total_wall`（仅 valid deck，`:279-281`）；
  逐 deck `ratio = mixed_wall/ref_wall`（`:292`）。
- **排除**：任一端 CRASHED/TIMEOUT/NOOUTPUT/MISSING 的 deck 被排除出求和与比值，但**列入
  `excluded`**（`:300-302`）。
- **门**（`:304-306`）：`ratio <= --target-ratio`（默认 **1.15**）且所有 deck
  `<= --max-deck-ratio`（默认 **2.0**）→ `verdict="PASS"`；否则 FAIL。
- **退出码**：PASS→`0`，FAIL→`2`（`:1052`）；缺二进制/重建失败→`1`。

### 12.2 CLI（`timebench_mystran.py:862-906`）

`-x/--mixed-exe`、`-r/--ref-exe`、`--build-dir`、`--repeat`(3)、`--min-time`(0.05)、
`--timeout`(180，`max(timeout,60)` `:908`)、`--target-ratio`(1.15)、`--max-deck-ratio`(2.0)、
`--top`(10)、`-d/--deck-dir`、`--quick`、`--label`、`--rebuild-mixed`、`--rebuild-ref`、
`--jobs`、`--diagnose`(5)/`--no-diagnose`、`--extra`、`--build-mode`(release)。

### 12.3 输出（`<build_dir>/timebench/<label>/`）

`report.md`、`report.json`、`times.csv`（表头 `deck,mixed_ok,mixed_wall,mixed_cpu,
ref_ok,ref_wall,ref_cpu,ratio`）、火焰图 `work/flame_*.svg`、逐 deck 工作目录。
`report.json` 顶层键（`:308-353`）：`generated`/`state`/`binaries`/`params`/`totals`/
`parity`/`hot_top`/`worst_ratio_top`/`excluded`/`per_deck`（`diagnostics` 仅诊断时加）。

### 12.4 禁止

- 效率问题是**所有 stem 累积的系统性问题**，不要用二分法找"个别坏 stem"（`SKILL.md:28-29`）。
- 计时对比必须用 `origin_release`，**不要用** `fort_ref/bin/mystran`（带 DBG 的非 Release）
  （`SKILL.md:42-44`）。
- 修 `src/` 必须 generic 且 TDD（性能修复也要有可复现测试）（`SKILL.md:163`）。
- 正确性缺陷走 TDD，不归性能任务（`SKILL.md:187-189`）。

> **漂移**：`--ref-exe` help 写 `fort_ref`，而 `DEFAULT_REF` 实为 `origin_release`
> （`timebench_mystran.py:866` vs `:57`）。→ §附录 D.10。

---

## 13. `grill-me` — 计划拷问（纯人工交互）

| 项 | 内容 |
|---|---|
| 名称 | `grill-me`（`.github/skills/grill-me/SKILL.md:2`）；`user-invocable: true`（`:5`） |
| 职责 | 就一个计划的每个方面反复拷问用户，直到达成共识（`:8-10`） |
| 层 | 无（纯人机交互） |
| 输入/输出 | 输入=计划/话题；输出=对话，**无文件、无 JSON、无退出码** |

仅有一条共享约束（临时文件只写 `.gitignore` 覆盖目录，`:12-14`）。

---

## 14. `f2c-siege` — **不是 edd-loop 之外的第二个 skill，而是它的旧副本**

**事实（以代码/文件为准）**：`.github/skills/f2c-siege/SKILL.md:2` 的 frontmatter 是
`name: edd-loop`。它是 `edd-loop` skill 的**旧版近重复**（md5 不同）。唯一实质差异在
交接语：

| 行 | f2c-siege | edd-loop |
|---|---|---|
| 测试提交 | `# 2. commit it (no src/ changes)`（`:99`） | `# 2. script commits it (et_commit) — agent leaves it UNTRACKED`（`:99`） |
| 交接步骤 3 | "commit the test case immediately once it passes the legal criteria"（`:113`） | "**Leave the test case untracked… STOP**…agent must NOT run any git write command"（`:113-118`） |

`f2c-siege` 的表述**过时**（会让 agent 自己 commit，触发 §1.6 描述的永久重试缺陷）。
→ 视为废弃副本，见 §附录 D.2。

---

## 15–16. ALCorpora 的 PDD skill（`fetch-benchmark-project` / `onboard-project`）

> `ALCorpora` 是 git submodule（`.gitmodules`：url `https://github.com/LurkerPhD/ALCorpora.git`，
> branch `master`）。这两个 skill 是 **PDD 层**：把真实项目下载，并把其构建/验证方式
> **采成私有协议**，供 EDD 消费。它们**不转换任何东西**——`onboard-project/SKILL.md:402-405`
> 明说"It does not convert anything, run any pipeline, or build the project. It reads one
> build and writes one file."

### 15. 家族关系与调用入口

```
bench.py  (ALCorpora/bench.py, 11 个原子操作: tree/wipe/plan/verify/evidence/row/
           extract/capture/cases/fetch/admit  bench.py:477-489)
   ├── fetch   → admit.main(...)            # fetch-benchmark-project 的驱动        bench.py:457
   ├── admit   → 前置 --readmit 再走同一路   #                                        bench.py:461-475
   ├── extract / capture / cases → 走 onboard-project 的机制                        bench.py:324-445
   └── …
```

- `fetch-benchmark-project`（`.github` 之外，位于 `ALCorpora/skills/fetch-benchmark-project/`）
  **使用** `onboard-project` 的抽取器：`fetch.py:455-457` 调
  `alcorpora.onboard.extract.extract_and_prove`、`:483` 调 `capture_verification`。
- `onboard-project/scripts/onboard.py` 是"机械的那一半"，skill 是它的包装。

### 15.1 `fetch-benchmark-project` — 把一个合法项目收进 `benchmark/`

| 项 | 内容 |
|---|---|
| 名称 | `fetch-benchmark-project`（`ALCorpora/skills/fetch-benchmark-project/SKILL.md:2`）；`user-invocable: true`（`:5`） |
| 一句话职责 | 把一个**合法**项目拉进 `benchmark/`、编号、记录它的两份协议（`SKILL.md:3`） |
| 层 | PDD |
| 被谁调用 | **人工**：`bench.py fetch <url-or-path> --name X`（`SKILL.md:45`）；→ `admit.main`（`bench.py:457`） |
| 脚本 | `ALCorpora/skills/fetch-benchmark-project/scripts/fetch.py`（673 行）；真正的 argparse 在 `ALCorpora/admit.py:683-722` |

**合法性四步**（`SKILL.md:19-28`）：① 本地能构建 ② 本地能验证 ③ §A 协议能 replay 项目
④ §B 计划在项目上**且**在 replay 上为绿。第 3/4 步失败**不是拒绝**，而是"下一个要开发的
东西"——记录哪一步失败及原因（`SKILL.md:30-31`）。无构建系统/无套件的遗留项目按无协议
+ 书面理由接收（`SKILL.md:33-40`）。

**CLI**（权威在 `ALCorpora/admit.py:683-722`；`fetch.py:main` 自己不解析，直接交给
`admit`，`fetch.py:648-669`）：

| arg | 默认 | 含义 |
|---|---|---|
| `source`（位置） | — | github url 或本地路径 |
| `--name` | `None`（源 basename） | 语料名 |
| `--configure` | `cmake -S {src} -B {src}/build -G Ninja` | 配置命令 |
| `--build` | `cmake --build {src}/build` | 构建命令 |
| `--test` | `ctest --test-dir {src}/build` | 测试命令 |
| `--tree-subdir` | `build` | 构建树在项目下的位置 |
| `--prepare` | `None` | JSON 列表，`{check, run}` 幂等操作 |
| `--readmit` | store_true | 重新接收 |
| `--facts` / `--declaration` | `None` | 传给抽取器的输入（**传入而非搜索**） |
| `--agent-cmd` | `$ALCORPORA_AGENT_CMD` 否则 `claude` | agent 命令 |
| `--max-agent-calls` | `6` | agent 调用上限 |

**环境变量**：`ALCORPORA_AGENT_CMD`（`admit.py:91`）。

**输出**：

- 目录 `benchmark/<NNN>-<name>/`，NNN = 最小空闲号（**"最小空闲"非"最大+1"**，失败的
  项目会把号码让出来复用，`fetch.py:85-101`）。`001-005` 是入库的最小样例，`006+` 是
  整个第三方 checkout（**不入库**）；`protocol.json`、`verification_plan.json`、构建树、
  `origin_release/` 都是**生成产物，永不入库**（`SKILL.md:180-203`）。
- `benchmark/benchmark.csv`，列（`fetch.py:38-40`）：
  `number,name,language,build_system,verification,native,build_protocol_a,verify_on_project_b,verify_on_replay_b,status,notes`；
  `record_row` 是**合并**写（判定列由运行产出，描述列说明项目**是什么**）（`fetch.py:43-82`）。
- `dest/protocol.json`（`fetch.py:477`）、`dest/verification_plan.json`（`:495,531`）、
  `dest/origin_release/`（`:497-520`）、`dest/.work/`（成功后删，`:565`）。
- 退出码（`fetch.py:19,369-371`）：`0` 合法 / `1` 不合法 / `2` 用法错误。
  `status` 列取值：`PASS` / `FAIL_B_PLAN` / `FAIL_B_REF` / `FAIL_B_FLAT`。

**禁止**（原文）：

- 非项目原因的拒绝是**工具缺口**：要扩规则（`onboard-project` 会指出每条规则在哪），
  "**never** to work around it in this loop with a hand-made protocol or plan"
  （`SKILL.md:83-87`）。
- "**Use `bench.py`, not a hand-written equivalent.**"（`SKILL.md:89-96`）。
- 遗留项目**不要发明构建系统**（`SKILL.md:38-40`）。
- 过程要自己跑完，**不要中途停下问用户**（`SKILL.md:56-59`）。

### 15.2 `onboard-project` — 从一个已能构建的项目读出私有协议并证明它

| 项 | 内容 |
|---|---|
| 名称 | `onboard-project`（`ALCorpora/skills/onboard-project/SKILL.md:2`）；`user-invocable: true`（`:5`） |
| 一句话职责 | 从一个**已经能构建**的项目里读出私有协议（`protocol.json`），并**用重建证明它**（`SKILL.md:3`） |
| 层 | PDD |
| 被谁调用 | **人工** `bench.py extract`/`capture`/`cases`（`bench.py:324-445`）；**程序化**由 `fetch-benchmark-project` 调 `extract_and_prove`/`capture_verification`；独立脚本 `scripts/onboard.py` 是 skill 包装的机械部分 |
| 脚本 | `ALCorpora/skills/onboard-project/scripts/onboard.py`（341 行） |

**CLI**（`onboard.py:100-148`）：

| arg | 默认 | 含义 |
|---|---|---|
| `build_tree`（位置） | — | 构建系统运行所在目录 |
| `--tree-root` | `None`（构建树的父） | `${TREE}` 的含义 |
| `--out` | `<tree-root>/protocol_fortran.json` | 协议输出 |
| `--config` | `None` | 把协议路径 **MERGE** 进语料 config |
| `--comment` | `''` | 注释 |
| `--declaration` | `None` | **传入而非搜索** |
| `--facts` | `None` | 事实来源 |
| `--prepare` | `None` | 幂等准备操作（**不列 submodule**） |
| `--build` | `None` | 消费方可读的工具链附加信息 |
| `--skip-plan` | store_true | 不生成验证计划 |
| `--project-root` | `None` | 读 `.gitmodules`（`SKILL.md:66` 的 `own_roots_for`） |

**环境变量**：无。

**输出**：协议写到 `--out`（`onboard.py:211-213`）；`<root>/verification_plan.json`
（`:299-300`，除非 `--skip-plan`）；**MERGE** 进 `--config`（设 `comment`/`protocol`/
`policy_flags`/`optimize`，`:232-256`）——docstring 强调是**合并而非覆盖**
（"Overwriting would look like it worked … while the corpus quietly lost the wiring"，
`onboard.py:25-28`）。

**退出码**：`0` 已证明 / `1` 拒绝或未证明 / `2` 用法（`onboard.py:30`）；`1` 出现在
`:194`（抽取被拒）、`:202`（协议有问题）、`:288`（无验收计划）、`:297`（计划有问题）、
`:332/:337`（参考跑不起来/FAIL）；prepare 失败时**透传该 op 自己的返回码**（`:96,224`）。

**`protocol.json` 顶层键**（模板 `reference/protocol-template.json`；实现
`ALCorpora/alcorpora/private_protocol.py:496-507`）：

```
protocol_version, capture{tree,layout}, compile_commands[], generated_inputs[],
products[], build{}, prepare[], own_roots[], tests[], support_files[], comment
```

- `compile_commands[]` 条目：`directory,command,file,output,stem,language,provides,uses,preprocess`。
- `products[]` 条目：`output,kind('exe'|'archive'),shared,stems[],libs[],driver,command,directory,flags`。
- `prepare[]`：`{op, check{shell|path,exists}, run}`。
- **两种路径拼写是承重的**（模板 `:28-35`、`SKILL.md:72-79`）：在 `${TREE}` 下 replay
  **制造**它；绝对路径 replay 只**读**它；"A bare `$` is refused."
- `build{}` "全部可选；**本工具中没有任何东西按它们分支**"（模板 `:204`）。

**`verification_plan.json` 顶层键**（模板 `reference/verification-plan-template.json`；
实现 `ALCorpora/alcorpora/verification_plan.py:285-299`）：

```
plan_version, target{kind:'product'|'tree',product,dirs[]}, protocol,
cases{kind:'one_per_dir'|'case_list'|'build_system_tests', root, exclude[],
      id{from}, input{name,id_spelling{lower,remove}}, skip_without_input},
inputs{from:'input_only'|'case_dir', exclude_suffix[]},
staging[{op:'env'|'mkdir'|'symlink'|'substitute'|'alias', ...}],
run{kind:'process'|'suite', argv[], cwd, exit_accept[], case_timeout_s, jobs},
produced[{name,as}], golden{source:'reference_run'|'none', root, path, stamp},
assertions[{kind:'artifact'|'text_lockstep'|'field_assertion'|'self_report'|'metric', ...}],
chains{order{}, carry{as}}, report{repeats}, summary{require_zero[], require_min{}},
provenance, comment
```

三条模板点名的拒绝不变量（模板 `:21-36`）：`summary.require_min` 必须存在且非零；
`process` 运行必须声明 `inputs.from`；`golden.source: none` 必须点名 `stamp`。
`SKILL.md:251-257` 说 `problems()` 才是权威。

**幂等不变量（代码强制）**：

1. **prepare 操作最多跑一次**——`onboard.py:74-97` `_run_prepare`：每个 op 用
   `_prepare_is_done(op, base)`（`:59-71`）查 `op['check']['path']`；已就绪 → 打印
   "already done, skipping" 且**永不执行**（`:89`）。`--skip-plan` 也仍会跑它们
   （`:214-225`）。由 `tests/test_prepare_ops_run_at_most_once.py` 钉住。
2. `fetch.py` 的 `--prepare` 同属性，经 `_prepare_done`（`fetch.py:223-239`）。
3. submodule 抓取幂等——`git submodule status` 无未完成项即返回（`fetch.py:135-169`）。
4. 编号复用而非留洞（`fetch.py:85-101`）。

**禁止**（原文）：不能从源码**推断**编译命令（`SKILL.md:41-45`）；不得手写计划
（`SKILL.md:209-211`）；比较规则**必须声明、绝不搜索**（`SKILL.md:230-234`）；绝不把
diff 判成"合理"就放过（`SKILL.md:362-366`）；需要某个子命令而它不存在时**不要在旁边
自己写一个**，要上报（`SKILL.md:393-400`）。

**该 skill 的测试**（`ALCorpora/skills/onboard-project/tests/`，11 个文件；`conftest.py:1-22`
说明它们测的是 skill 自己的 `alcorpora/onboard/` 实现而非转译器 `src/`）：

| 文件 | 断言 |
|---|---|
| `test_onboard_extracts_a_protocol_from_a_build.py` | 单元来自构建（排除 orphan）、每 stem 一条可用命令、stem 无扩展名、produces/uses 图、`${TREE}` 重根、JSON 往返 |
| `test_onboard_reads_a_make_build.py` | 手写 Makefile 经 `make -Bn` 出单元；链接行里的源有自己的 `-c`；`ar crs` 成员；`${TREE}` 是推断而非给定 |
| `test_onboard_spells_generated_sources_under_the_tree.py` | 生成输入与产物须以 `${TREE}` 开头；相对根被拒 |
| `test_onboarded_protocol_drives_a_real_build.py` | 闭环：真实构建→协议→全新构建；无 `${TREE}` 残留；程序打印 `84` |
| `test_prepare_ops_run_at_most_once.py` | 幂等四条 + `DEFAULT_POLICY_FLAGS == ('-falign-functions=64','-DF2C_NO_BLAS')` |
| `test_the_plan_is_verified_where_it_was_written.py` | 计划在它自己的目录被验证 |
| `test_the_selfcheck_finds_only_what_it_built.py` | 缺 `command` 的产物进 `report.missed` |
| `test_the_skill_reads_how_a_project_is_verified.py` | 读项目自己的三种验收声明形态；拒绝无声明/含糊同胞 |
| `test_the_skill_reads_what_a_project_vendored.py` | `.gitmodules` → `gitmodules_paths`；vendored 子树排除出 `own_roots` |
| `test_flat_cmake_regenerates_generated_sources.py` | CMake 生成 `computed.f90` 走 `${TREE}`，replay 打印 `42` |
| `conftest.py` | 把 repo root 放进 `sys.path` |

**与 ALForce 的唯一耦合**：`DEFAULT_POLICY_FLAGS`（`onboard.py:49-56`）
`('-falign-functions=64','-DF2C_NO_BLAS')`——注释云云这是 deepf2c 全局构建策略（对齐是
一个已测的相位布局回归修复，BLAS 开关把外来库挡在链接行外），**非语料事实**；代码证实
它是硬编码常量、不从语料 config 读（`test_prepare_ops_run_at_most_once.py:79-93` 钉住）。

---

## 附录 A. `config.json` 契约（skill 的输入基础设施）

`config.json` 顶层三键（实测）：`prompt`、`edd`、`agent`。

### A.1 `prompt`（任务书模板）

`prompt` 是 键→**字符串列表**（`scripts_v2/edd/tdd.py:24-28` 读出并 `'\n'.join`）。
实测键：`tdd`、`error_to_test`、`error_to_test_baseline`、`commit_fix`、`commit_gap`。

| 键 | 消费者 | 状态 |
|---|---|---|
| `tdd` | `scripts_v2/edd/tdd.py:36` | ✅ 脚本消费 |
| `error_to_test` | `scripts_v2/edd/fix.py:40-43` | ✅ 脚本消费 |
| `error_to_test_baseline` | 同上 | ✅ 脚本消费 |
| `commit_fix` | **无** | ⚠️ 无脚本消费者 |
| `commit_gap` | **无** | ⚠️ 无脚本消费者 |

### A.2 `agent`（agent profile 数组）

每项 `{name, args}`；`args[0]` 是可执行文件，`{prompt}` 占位符被替换为实际 prompt 文本，
`{continue}` 被替换为 `--continue` 或丢弃（`scripts_v2/util/agent_runner.py:203-207,216-277`）。
找不到 profile 时回退 `{"name":"default","args":["opencode","run","{prompt}"]}`
（`agent_runner.py:53-54`）。超时返回约定退出码 `124`（`agent_runner.py:137`）。
实测 profile：`reasonix`、`opencode`、`copilot`、`claude`、`codex`。

### A.3 `edd`（调参）

`retry_reset_states`、`fix_trigger_states`、`max_fix_attempts`、`max_verify_retries`
（`scripts_v2/edd/config.py:32-61`），另 `agent_timeout_min`（`scripts_v2/edd/agent.py:20-30`，
0/缺失 = 不限时，默认 120）。

---

## 附录 B. 报告 / 状态文件 schema 速查

| 文件 | schema | 权威实现 |
|---|---|---|
| `tdd_log/<id>_report.json` | §5.3 | `scripts_v2/edd/report.py:109-185` |
| `<target>/f2c_state.json` | `{stem_status:{key:StemState}, updated}` | `scripts_v2/edd/state.py:121-128` |
| `todo_v2.yml` | 三段 `open/done/skip`（**section 即状态权威**，无 per-entry status 字段） | `scripts_v2/edd/todo_v2.py:1-30,157-260` |
| `bisect_ckpt.json` | `{clean,suspect,bad,log_seq,pending,cur_converted,updated}` | `scripts_v2/edd/modules/bisect_mods.py:786-796`（写）/ `:219-254`（读） |
| `timebench/report.json` | §12.3 | `timebench_mystran.py:308-353` |
| `protocol.json` | §15–16（PDD） | `ALCorpora/alcorpora/private_protocol.py` |

`todo_v2.yml` 条目字段（`todo_v2.py:73-84`）：`id,status,kind,stem,test,fail_type,
configs,log_path,created,retries,body`；`status` 不写入文件（由 section 推断，`:88-108`）。
`MANAGED_KINDS = set(runner.ALL_KINDS)`（`todo_v2.py:384`）。

---

## 附录 C. 退出码总表

| 脚本 | 退出码 |
|---|---|
| `edd_loop.py` | `0` 正常；`1` ABORT（`edd_loop.py:110-114`） |
| `tdd_loop.py` | `0` 非 ABORT；`1` ABORT；`--reopen` 失败 `2`；`--commit` `0/1/2`（§5.4） |
| `find_bad_apples.py` | `0` 正常；`1` ABORT（`find_bad_apples.py:79`） |
| `full_cpp_sweep.py` | `0` 成功；`1` giveup/预算耗尽（`:221,228,234`） |
| `isolate_stem_check.py` | `2/3/4` 及透传 bench CLI（§2.5） |
| `bisect_seed.py` / `bisect_promote.py` | `0` 成功；`1` 输入错误（§11） |
| `timebench_mystran.py` | `0` PASS；`2` FAIL；`1` 前置错误（§12.1） |
| `convert_project.py` | `1` config/protocol 错误、pipeline 失败（§4.4） |
| `agent_runner` | 超时 `124`（`agent_runner.py:137`） |

---

## 附录 D. 文档漂移清单（SKILL.md/注释 stale，以代码为准）

> 纪律要求：凡 SKILL.md 与脚本代码冲突，**以代码为准**。以下为实测清单。

| # | 漂移 | SKILL.md 说法 | 代码事实 |
|---|---|---|---|
| D.1 | `commit_fix`/`commit_gap` 模板无消费者 | `alforce-tdd/SKILL.md:69` 说走 `prompt.commit_fix` | 全库仅 2 处 `_load_prompt`，不读这两键（`tdd.py:36`、`fix.py:43`） |
| D.2 | `f2c-siege` 是 edd-loop 旧副本 | 目录名 `f2c-siege` | frontmatter `name: edd-loop`（`f2c-siege/SKILL.md:2`），表述过时（§14） |
| D.3 | `edd-loop` 的 `-j/--jobs` | flag 表列出 `-j/--jobs`（`edd-loop/SKILL.md:69`） | CLI **无** `--jobs`；恒定全核（`edd_loop.py:93`） |
| D.4 | codegen-check 目录两种拼写 | `tests/codegen_check/`（`f2c-error-to-test/SKILL.md:34`） | `config.json` 与 `edd-error-to-test` 用 `tests/e2e_codegen_check/` |
| D.5 | isolate 的基准跑法 | `scripts_v2.edd.bench_cli`（`edd-error-to-test/SKILL.md:170-175`） | `python3 -m alcorpora.verify.cli`（`isolate_stem_check.py:312-314`） |
| D.6 | `convert_project --jobs` | help 称"passed to pipeline"（`:422-423`） | 解析后**从未消费**（未进 argv） |
| D.7 | `convert` config 格式 | 文档 `source_dirs`（`convert/SKILL.md:19-26`） | 代码要求 `protocol`（`convert_project.py:128-133`） |
| D.8 | `tdd_loop -j` | docstring 列 `[-j N]`（`tdd_loop.py:15`） | parser 无 `-j`；默认 `jobs=16`（`tdd_mods.py:432,444`） |
| D.9 | `f2c-perf-repro` 的 bench 命令 | `scripts_v2.edd.bench_cli`（`f2c-perf-repro/SKILL.md:119`） | `bench_cli.py` 在当前树已删除（git status `D`） |
| D.10 | `timebench --ref-exe` help | 写 `fort_ref/bin/mystran`（`:866`） | `DEFAULT_REF` = `origin_release`（`:57`） |
| D.11 | `alforce-tdd` 描述 v1 接口 | `run.py`、`todo.md`、`agent_runner.py`（`alforce-tdd/SKILL.md:29,37,39`） | 现为 `scripts_v2/tdd_loop.py` + `todo_v2.yml` |
| D.12 | `edd-loop`/AGENTS 引用 `onboard-corpus` | `edd-loop/SKILL.md:137-138`、`AGENTS.md` | 该 skill 已迁入 `ALCorpora` submodule 并改名 `onboard-project`（见下） |

**D.12 的准确经过**（子代理 git 考证）：`onboard-corpus` 被**整体迁出** deepf2c 到新建的
`ALCorpora` submodule（`b8001a6`），在 submodule 内改名为 `onboard-project`（`0232a23`，
git 记录为真正的 rename `R099`/`R100`）。父仓库里 `git log` 从未记录删除——那是**工作树
中已 staged 但未提交**的删除（`git status --porcelain` 显示 12 个文件 `D`，与 `A .gitmodules`、
`A ALCorpora` 同批）。新 SKILL.md 比父仓库 HEAD 版更新（协议形状从 `"compilation":[...]`
数组改成 `compile_commands`/`to_cc` 对象形状，见 `ALCorpora/skills/onboard-project/SKILL.md:55-60`）。
→ 引用的正确目标是 `ALCorpora/skills/onboard-project/`。

---

## 附录 E. 待确认

1. `commit_fix`/`commit_gap` 两个 prompt 模板是"预留未接线"还是"曾由已删除脚本消费"——
   未在代码中找到历史消费者。
2. `edd-loop` SKILL 里的 `-a edd`（`SKILL.md:54`）指 `config.json["agent"]` 中名为 `edd`
   的 profile；实测 agent 列表无 `edd`，`--agent` 的 `choices` 来自 `list_agent_names()`——
   实际使用需以当前 `config.json` 为准。
3. `mystran-timebench` 无 `user-invocable` 键，也无脚本引用；其发现路径（谁在何时跑它）
   在代码中无强制约束，`待确认`。
