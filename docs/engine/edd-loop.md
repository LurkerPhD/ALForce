# EDD 循环引擎 — 开发设计文档

> 读者假设：完全不了解本项目。本文只依据代码本身下结论。
> docstring/注释可用来定位，但不作为事实依据；只能靠注释支撑的结论会显式标注
> 「注释云云，代码未证实」。每条论断附 `相对路径:行号`。
> 所有路径相对 `/home/lurker/deepf2c`。

---

## 0. 阅读前提 — 一个必须首先纠正的命名假设

任务把「EDD 循环引擎」等同于 `scripts_v2/edd/runner.py`。**这个等同是错误的**，
先把它讲清楚，否则整篇文档都会错位。

`scripts_v2/edd/runner.py` 的模块 docstring 第一行是
`"""test.py v2 core — structured test runner."""`（`scripts_v2/edd/runner.py:1`），
它的公开入口是 `run_all()`（`scripts_v2/edd/runner.py:1483`），职责是
**把一个测试名集合在若干 (编译器, 整数宽度) 配置下跑完并返回 `RunResult` 列表**。
它内部所有标识符都是测试域：`RunStatus`（82）、`RunResult`（127）、
`discover_tests`（266）、`classify_test`（325）、`run_config`（486）、
`run_all`（1483）。整个 `runner.py` **没有出现任何 stem / cycle / flip / benchmark 循环**
（`grep -n 'stem\|cycle\|flip\|benchmark' scripts_v2/edd/runner.py` 的命中全部在
注释里，例如 644、686 行，指的是「single-stem run」这种调用者的说法，不是它自己的逻辑）。

**真正的 EDD 循环是一段「flow」**，由 `scripts_v2/edd/mod.py` 的模块框架执行，
主体在 `scripts_v2/edd/modules/edd_mods.py`：

```
scripts_v2/edd_loop.py            CLI 入口
  └─ EddContext                   一次运行的全部可变状态 (edd/context.py:22)
  └─ edd_mods.edd_flow(ctx)       返回 flow 列表 (edd/modules/edd_mods.py:635)
  └─ mod.run_flow(ctx, flow)      解释器 (edd/mod.py:111)
        └─ 每个 flow 项是一个「模块」(edd/mod.py:53 register)
              └─ 模块调用 runner.run_all()      ← 测试后端
              └─ 模块调用 build.build_and_bench() ← 构建 + 基准
```

因此本文的组织是：

- **第 2 章** CLI 入口（三个脚本）；
- **第 3 章** flow 解释器 `mod.py`；
- **第 4 章** EDD 主循环（`edd_mods.py`，**逐阶段/逐函数，这是任务说的「主循环」**）；
- **第 5 章** `runner.py` 逐函数（测试后端，逐行级）；
- **第 6 章** 另外三个 flow（tdd / error_to_test / bisect）；
- **第 7–12 章** todo、状态持久化、git 守卫、进度报告、失败分类、重试。

`__init__.py`（`scripts_v2/edd/__init__.py:11-26`）只做一件事：把
`scripts_v2`、`scripts_v2/util`、`.github/skills/convert/scripts` 加进 `sys.path`，
并 `import scripts_v2` 以触发 PDD 子模块 `alcorpora` 的路径引导
（`scripts_v2/edd/__init__.py:24-26`）。

---

## 1. 组件地图

| 文件 | 行数 | 角色 |
|---|---|---|
| `scripts_v2/edd_loop.py` | 119 | EDD 循环 CLI 入口（resume/reset/retry/allcpp） |
| `scripts_v2/tdd_loop.py` | 97 | TDD 修复循环 CLI 入口 |
| `scripts_v2/find_bad_apples.py` | 84 | 二分定位坏 stem 的 CLI 入口 |
| `scripts_v2/edd/mod.py` | 182 | flow 解释器：信号、Loop、Branch、模块注册表 |
| `scripts_v2/edd/context.py` | 163 | `EddContext`：一次运行的全部状态与路径 |
| `scripts_v2/edd/modules/edd_mods.py` | 674 | EDD 主 flow 的模块与 `edd_flow()` 工厂 |
| `scripts_v2/edd/modules/tdd_mods.py` | 529 | TDD flow 的模块与 `tdd_flow()` |
| `scripts_v2/edd/modules/error_to_test_mods.py` | 506 | `--fix` 的 fix_flow（gap 提取 → tdd） |
| `scripts_v2/edd/modules/bisect_mods.py` | 962 | 二分 flow 的模块与 `bisect_flow()` |
| `scripts_v2/edd/runner.py` | 1909 | **测试执行后端**（CMake/Ninja/CTest 封装） |
| `scripts_v2/edd/build.py` | 168 | `build_and_bench()`：混合构建 + 基准一个 choke point |
| `scripts_v2/edd/decision.py` | 144 | 纯决策函数：选 stem、分类状态、推进 |
| `scripts_v2/edd/state.py` | 142 | `StemState` 枚举 + `f2c_state.json` 读写 |
| `scripts_v2/edd/reconcile.py` | 144 | `cpp_candidates` 存在性/新鲜度检查与重转换 |
| `scripts_v2/edd/f2c.py` | 192 | 调 pipeline 生成 `cpp_candidates`，标记 F2C_FAIL |
| `scripts_v2/edd/todo_v2.py` | 575 | `todo_v2.yml` 表格的解析/写回/生成/同步 |
| `scripts_v2/edd/report.py` | 195 | agent 报告契约 `tdd_log/<id>_report.json` 校验 |
| `scripts_v2/edd/gitguard.py` | 140 | 路径分类、关键路径洁净检查、回滚、提交前守卫 |
| `scripts_v2/edd/tdd.py` | 142 | TDD 任务书装配、`git_guard_check`、`commit_src` |
| `scripts_v2/edd/verify.py` | 245 | 验证：gap 必须 FAIL、全量回归并同步 todo |
| `scripts_v2/edd/progress.py` | 302 | 终端实时进度条 + 结果汇总表 |
| `scripts_v2/edd/webprogress.py` | 186 | 浏览器进度页的三个 JSON 产物 |
| `scripts_v2/edd/count.py` | 85 | `StemStats`（状态统计） + `test_summary` |
| `scripts_v2/edd/gap.py` | 136 | gap 测试路径分类、清理、报告归档 |
| `scripts_v2/edd/generic_builder.py` | 756 | 唯一 builder 实现（七成员契约） |
| `scripts_v2/edd/flip.py` | 221 | 纯函数：状态表 → 单形态协议（哪些 stem 走 C++） |
| `scripts_v2/edd/config.py` | 255 | 配置加载、`Tuning` 调节项、setup 脚本 |
| `scripts_v2/edd/agent.py` | 60 | agent 调用包装（超时、日志） |
| `scripts_v2/edd/dependency.py` | 385 | MODULE/USE 依赖索引与分层 |

外部依赖（不在 `scripts_v2/edd/` 下）：

| 模块 | 说明 |
|---|---|
| `alcorpora.verify.log` | 日志：`log.action/raw/step_header/write_log/install_tee`，`Action` 枚举 |
| `alcorpora.verify.reference` | 基准：`ensure_origin`、`run_benchmark_suite`、`extract_fail_details` |
| `alcorpora.verify.counts.BenchCounts` | 基准输出解析（`p/diff/timeout/crash/total`） |
| `git_utils` | `git_status/git_dirty/git_checkout/git_commit/git_head/...` |
| `agent_runner` | `list_agent_names`、`load_agent_config`、`run_agent` |
| `convert_project` | `.github/skills/convert/scripts` 下的转换脚本（`generate_state`、`run_pipeline`） |
| `scripts_v2/build_plan` | `resolve`、`from_plan`、`instance_tree`：把 corpus 配置解析成源清单 |

---

## 2. CLI 入口

### 2.1 `scripts_v2/edd_loop.py`

`main()`（`scripts_v2/edd_loop.py:41`）流程：

1. 建 `argparse` 解析器（`edd_loop.py:42-76`）。
2. 把位置参数 `start` 派生成四个布尔开关（`edd_loop.py:80-83`）：
   `args.resume = (start=='resume')`、`args.reset`、`args.retry`、`args.all_cpp`。
   **位置参数是初始状态的唯一真源**（注释如此，逻辑也确实只有这一处赋值）。
3. 加载配置，**延迟解析计划**：`config.load_config(Path(args.config), resolve_plan_now=False)`
   （`edd_loop.py:89`）。延迟的原因见 `edd_mods.py:170-183`：LAPACK 的计划来自
   编译数据库，而那是构建产物，必须等参考构建跑完才存在。
4. `target_dir = cfg['target_dir']`（`edd_loop.py:90`）。
5. **并行度是策略不是开关**：`args.jobs = runner._resolve_jobs(None)`
   （`edd_loop.py:93`），没有 `--jobs` flag。`_resolve_jobs`
   忽略入参恒返回 `max(1, os.cpu_count() or 1)`（`runner.py:463-483`）。
6. `log.install_tee(target_dir/'edd_loop.log')`（`edd_loop.py:95`）——之后所有
   输出同时进控制台与该日志。
7. `--fresh`：`shutil.rmtree(target_dir)`（`edd_loop.py:100-104`）。
8. 构造 `EddContext(cfg, args)`（`edd_loop.py:106`）。
9. `sig = run_flow(ctx, edd_mods.edd_flow(ctx))`（`edd_loop.py:109`）；
   `sig == ABORT` → 退出码 1，否则 0（`edd_loop.py:110-114`）。

**flag 逐个说明**：

| flag | 行号 | 语义 | 消费者 |
|---|---|---|---|
| `--config` / `-c` | `edd_loop.py:44` | 项目 JSON（默认 `f2c_nastran95.json`） | `load_config`（89） |
| `--fresh` | `46` | 启动前 `rmtree(target_dir)` | `edd_loop.py:100-104` |
| `start`（位置） | `48-57` | `resume`/`reset`/`retry`/`allcpp` | 派生成 80-83 的布尔量 |
| `-k` / `--keep-going` | `58` | 失败后继续 | `ctx.keep_going`（`context.py:70`），被 `stem_exit_check`（`edd_mods.py:603-608`）读 |
| `--fix` | `60` | FAIL/DIFF/TIMEOUT 时自动修 | `ctx.fix`（`context.py:71`），被 `stem_apply_fail`（`edd_mods.py:574`）读 |
| `--agent` | `65` | agent 档案名（来自 `list_agent_names()`） | `ctx.args.agent`（tdd/fix 各处） |
| `--incremental` / `-i` | `67` | **v2 中无消费者** | 见下 |
| `-s` / `--strategy` | `69` | `clean`/`overwrite`/`rotate`，默认 `overwrite` | `ctx.strategy`（`context.py:67-69`），被 `stem_reconcile_setup`（`edd_mods.py:503`）与 `bl_apply`（372）读 |
| `--mode` / `-m` | `72` | `debug`/`release`，默认 `debug` | `ctx.args.mode`（`context.py:38`、`generic_builder.py:708`） |
| `--advance` | `74` | 处理多少个 stem（`-1` 表示无限） | `ctx.advance`；被 `stem_select`（`edd_mods.py:466`）与 `bl_apply`（358）读 |

**`--incremental` 是死 flag（代码未证实其作用）**：定义在 `edd_loop.py:67`，
但全仓 `grep 'args.incremental'` 只命中该定义处，`scripts_v2/edd/` 下没有任何读者；
`context.py` 也不读它。真正的增量构建由 `ctx.strategy in ('overwrite','rotate')`
推出的 `ctx.incr`（`context.py:68`）决定，传给了 `build_and_bench` 的
`incremental`（`build.py:96-97`）。**结论：`-i` 目前不产生任何行为。**

### 2.2 `scripts_v2/tdd_loop.py`

`main()`（`tdd_loop.py:36`）：

| flag | 行号 | 语义 |
|---|---|---|
| `--agent` | `38` | agent 档案 |
| `--max-iterations` | `40` | 全局循环上限，默认 100；**只限制处理条目数，不限制单条目尝试次数** |
| `--entry` | `43` | 只处理指定 id（focus 模式） |
| `--commit` | `46` | 人工补录提交：`commit_entry(args)` |
| `--reopen` | `48` | 把 skip 条目重开为 open：`todo_v2.mark_reopen` |

`--commit` 分支直接返回 `commit_entry(args)`（`tdd_loop.py:52-53`）；
`--reopen` 分支调 `mark_reopen` 并返回 0/2（`tdd_loop.py:54-62`）。

非以上两者时构造 `FlowCtx(args=args, root=PROJECT_ROOT, todo_path=ROOT/'todo_v2.yml')`
（`tdd_loop.py:64-65`）。若给了 `--entry`，走内联的 focus flow（`tdd_loop.py:66-86`），
条件 `tdd_mods.focus_still_open`，body 为 `todo_focus_entry → agent_tdd_task →
check_report_contract → check_git_guard → branch(verify_kind) →
verify_full_regression → commit_src`；否则 `flow = tdd_mods.tdd_flow(args)`
（`tdd_loop.py:88`）。

返回码：`0 if sig != ABORT else 1`（`tdd_loop.py:92`）。注释说明
`NEXT` 与 `EXIT` 都算成功，`ABORT` 是唯一失败信号（`tdd_loop.py:90-92`）。

### 2.3 `scripts_v2/find_bad_apples.py`

`main()`（`find_bad_apples.py:36`）：

| flag | 行号 | 语义 |
|---|---|---|
| `--config` / `-c` | `39` | 配置 |
| `--batches` | `41` | 每层批次数，默认 3 |
| `--target` / `-t` | `43` | 要二分的状态集合（`nargs='*'`，默认 `['PASS']`） |
| `--all-cpp` | `47` | 先把全部 stem 当 C++ 试一次再二分；覆盖 `--target`，与 `--resume` 互斥 |
| `--resume` | `50` | 从 checkpoint 恢复 |
| `--fix` | `53` | 对孤立坏 stem 跑与 edd_loop 相同的 fix flow |
| `--agent` | `57` | agent 档案 |
| `--mode` / `-m` | `59` | `debug`/`release`，**默认 `release`**（与 edd_loop 默认 debug 不同） |

注意：这里 `load_config(...)` **没有** `resolve_plan_now=False`（`find_bad_apples.py:63`），
即二分流程在前端就解析计划。`args.jobs = runner._resolve_jobs(None)`（`find_bad_apples.py:72`）。
最后 `run_flow(ctx, bisect_mods.bisect_flow(ctx))`，`ABORT → exit 1`（`find_bad_apples.py:78-79`）。

---

## 3. flow 解释器 `mod.py`

`mod.py` 是一个极小的解释器。核心概念：

### 3.1 信号（模块返回值）

定义在 `mod.py:29-32`：

| 信号 | 值 | 含义 |
|---|---|---|
| `NEXT` | `'next'` | 继续下一个 flow 项 |
| `ABORT` | `'abort'` | flow 失败，非零退出 |
| `EXIT` | `'exit'` | 正常提前结束，零退出 |
| `RETRY` | `'retry'` | 重启当前 Loop 的 body（**不再检查 cond**） |

`run_flow` 的语义（`mod.py:111-123`）：顺序执行每个 item；收到 `NEXT` 继续，
**收到任何其他信号立即返回**；全部走完返回 `NEXT`。

### 3.2 数据结构

| 类型 | 行号 | 字段 |
|---|---|---|
| `FlowCtx` | `mod.py:35-50` | `args, root, todo_path, entry, entries, report, head_before, loop_limit` |
| `Mod` | `mod.py:53-59` | `name, desc, run: Callable[[Any], str], requires, produces` |
| `Loop` | `mod.py:62-68` | `name, body, cond=λTrue, max_iter=None, attempts=0` |
| `Branch` | `mod.py:71-76` | `name, cases: dict[str, list], selector=λ'default', default='default'` |

`MODULES: dict[str, Mod]`（`mod.py:79`）是全局注册表。

`register`（`mod.py:82-91`）：接受 `Mod` 实例或裸函数；裸函数用
`__name__` 作名、`__doc__` 作描述。整个 engines 的模块都用裸函数 + `@register`。

`flow_desc`（`mod.py:94-108`）只做人类可读的一行摘要，不参与执行。

### 3.3 执行

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `run_flow` | `(ctx, flow: list) -> str` | 顺序跑 flow；返回最终信号 | `113-123` |
| `_run_item` | `(ctx, item) -> str` | 分派 Loop/Branch/dict/模块名 | `126-144` |
| `_run_branch` | `(ctx, branch: Branch) -> str` | `selector(ctx)` 选 case 并跑其 body | `147-153` |
| `_run_loop` | `(ctx, loop: Loop) -> str` | 见下 | `156-182` |

`_run_loop` 的精确语义（`mod.py:164-182`）：

- `loop.attempts = 0` 重置；
- `while True:` 先查 `cond(ctx)`，false 则返回 `NEXT`（`166-167`）；
- `attempts += 1`；若 `max_iter` 非空且 `attempts > max_iter`，打印放弃日志、
  设 `ctx.loop_limit = (loop.name, attempts)`、**返回 `NEXT`**（`169-176`）——
  即「有界重试耗尽后优雅放弃」而不是 abort；
- 跑 body：`RETRY` → `continue`（**不重查 cond**，`178-179`）；
  `NEXT` → `continue`（重查 cond，`180-181`）；其他信号向上返回（`182`）。

`_run_item` 对 dict 形式（`{'loop': name, 'cond': fn, 'max_iter': n, 'body': [...]}`
和 `{'branch': name, 'selector': fn, 'cases': {...}, 'default': ...}`）的支持在
`mod.py:131-141`；模块名走 `MODULES[item].run(ctx)`（`143-144`）；
未知 dict 抛 `KeyError`（`142`）。

`_run_branch`：`case = selector(ctx)`；取 `cases.get(case, cases.get(default))`；
`None` 抛 `KeyError`（`mod.py:148-152`）。

---

## 4. EDD 主循环（`edd_mods.py`）—— 逐阶段

### 4.1 顶层阶段划分

`edd_flow(ctx)`（`edd_mods.py:635-674`）返回的完整列表（逐字）：

```
[
  'edd_git_critical',          # 638  守卫：关键路径脏则拒绝（仅当会写）
  'edd_prepare',               # 639  清日志目录 + 条件清理 build_test_v2_*
  'edd_setup_sources',         # 640  跑 setup_script
  'edd_ensure_origin',         # 648  参考（纯 Fortran）构建，必须在转换之前
  'edd_resolve_plan',          # 652  LAPACK：从刚生成的编译数据库解析计划
  'edd_ensure_candidates',     # 653  确保 cpp_candidates 存在且新鲜（可能转换）
  'edd_load_state',            # 654  读 f2c_state、按模式改状态、建依赖索引、排序
  {'loop': 'edd_loop',         # 655-672
   'cond': lambda c: True,     # 永远真 —— 退出靠循环体返回 EXIT
   'body': [
     {'branch': 'main_branch', 'selector': is_baseline, 'cases': {
        'baseline': ['bl_setup','bl_build_bench','bl_classify','bl_apply'],
        'stem':     ['stem_select','stem_mark_wip','stem_reconcile_setup',
                     'stem_build_bench','stem_classify',
                     {'branch':'stem_result','selector':stem_result_sig,
                      'cases':{'pass':['stem_apply_pass'],
                               'fail':['stem_apply_fail']}},
                     'stem_exit_check']}}}]},
  'edd_summary',               # 673  统计 + 关闭 web 事件
]
```

关键结构点：

- **外层循环 `cond` 恒真**（`edd_mods.py:656`）。循环不因条件退出，而是靠 body 内的
  `EXIT`（`bl_apply` 或 `stem_exit_check` 返回）终止；`_run_loop` 收到非 NEXT/RETRY
  信号即返回（`mod.py:182`）。
- **两个 branch 决定走 baseline 还是 stem**：`is_baseline(ctx)`（`edd_mods.py:68-69`）
  返回 `'baseline' if ctx.is_baseline() else 'stem'`；
  `EddContext.is_baseline()` 定义为「状态表里**没有任何** WIP」
  （`context.py:91-92`）。
- **stem 分支再分 pass/fail**：`stem_result_sig(ctx)`（`edd_mods.py:72-73`）返回
  `'pass' if ctx.stem_result == st.STATE_PASS else 'fail'`。

### 4.2 阶段 A：guard 与准备

| 模块 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `edd_git_critical` | `(ctx) -> str` | 关键路径脏则拒绝，**但只在会写时** | `108-146` |
| `edd_prepare` | `(ctx) -> str` | `ctx.clean_log_dir()` + `ctx.purge_build_test_dirs()` | `150-153` |
| `edd_setup_sources` | `(ctx) -> str` | `run_setup_if_needed(ctx.cfg)` | `157-166` |
| `edd_resolve_plan` | `(ctx) -> str` | `config.ensure_plan(ctx)`，失败 ABORT | `170-195` |
| `edd_ensure_candidates` | `(ctx) -> str` | `reconcile.ensure_current(ctx, reset=(not ctx.args.resume))` | `199-201` |
| `edd_ensure_origin` | `(ctx) -> str` | `bench.ensure_origin(ctx, mode, timeout=1800)`，失败 ABORT | `276-279` |

`edd_git_critical` 的分支（`edd_mods.py:121-146`）：

- 取 corpus 守卫前缀 `corpus_guard_paths(cfg, PROJECT_ROOT)`
  （`gitguard.py:25-46`，从 `corpus_root` / `target_dir` 推出两个 repo 相对前缀）；
- `check_critical_clean(...)`（`gitguard.py:106-121`）返回脏的关键路径；
- 若脏且 `ctx.fix` 为真 → 打印全部（前 20 条）并返回 `ABORT`（`134`）；
- 若脏但非 `--fix` → 打 WARN 后 `NEXT`（`135-138`）；
- 干净则另查非关键路径脏并打 WARN（`139-146`）。

`edd_load_state`（`edd_mods.py:204-272`）是本阶段最重的一步：

1. `ctx.stem_status = st.load_state(ctx.state_path)`（`206`）；
2. `_prune_units_the_corpus_does_not_own(ctx)`（`207`，定义在 `76-103`）：
   用计划的源集与合作 `owned` 集合求差，删掉状态表里 corpus 不再拥有的 unit，
   有变化才 `save_state`；
3. 按模式改状态（`208-226`）：
   - `all_cpp`：**全部改成 PASS**（`217-220`）；
   - `reset`：`st.reset_all` → 全部 TODO（`221-223`）；
   - `retry`：`st.reset_retry(stem_status, ctx.tuning.retry_reset_states)`（`224-226`）；
4. `build_dependency_index(ctx)`（`228`，定义在 `32-65`）建 `ctx.deps` / `ctx.dep_order`；
   失败 → `ABORT`（`229-232`）；
5. **给计划里的每个源补 `setdefault(key, TODO)`**（`233-235`）；
6. **再建一次索引**（`236-243`），因为第一次用的是补键之前的状态（注释如此，逻辑也如此）；
7. `ctx.stem_line_counts = dependency.build_line_counts(...)`（`252-253`）；
8. `ctx.dep_order = [k for _layer, keys in dependency.layered_groups(
   ctx.deps, None, ctx.stem_line_counts) for k in keys]`（`254-255`）——
   **依赖层优先、层内按源码行数升序**；
9. 把 `stem_status` 按 `dep_order` 重排（`260`），`ctx.save()`（`261`）；
10. 发布一次 web 进度页（`266-269`，失败仅 WARN，不影响正确性）。

### 4.3 阶段 B：baseline（参考）迭代

触发条件：`is_baseline(ctx)` 为真，即状态表无 WIP（`context.py:91-92`）。
这意味着**第一个 cycle 走 baseline 分支，此后走 stem 分支**，因为 `bl_apply`
末尾会调 `advance_next` 把一个 TODO 标成 WIP（`edd_mods.py:362-366`）。

| 模块 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `bl_setup` | `(ctx) -> str` | 清 `curr/`、`ensure_current`、建目录、`_setup_build_dir` | `284-298` |
| `bl_build_bench` | `(ctx) -> str` | 建 + 跑基准，写 `baseline.log` | `302-321` |
| `bl_classify` | `(ctx) -> str` | `decision.classify` 得 `ctx.bl_status` | `325-341` |
| `bl_apply` | `(ctx) -> str` | 非 PASS → ABORT；PASS → 推进或 EXIT | `345-374` |

`bl_setup`（`284-298`）：`n_pass = 状态表里 PASS 数`（`285`）；打印 header 与
`ctx.stats_line()`；`rmtree(build_curr)`（`291-292`）；`reconcile.ensure_current(ctx)`
（`293`）；`mkdir` 并 `ctx.builder._setup_build_dir(build_curr, cpp_candidates_dir=...)`
（`294-296`）；把 `n_pass` 存进 `ctx.bl_n_pass`（`297`）。

`bl_build_bench`（`302-321`）**有两条完全不同的路径**：

- `ctx.bl_n_pass == 0`（还没有任何 PASS stem，即真正的第一次）：
  走 `builder._build_fort(build_curr, jobs, fflags, clean=True)`（`304-305`），
  再 `bench.run_benchmark_suite(exe, timeout=1800, cfg, origin_dir, build_dir)`（`308-310`），
  `exe = build_curr/'bin'/builder.BINARY_NAME`（`307`）；
  `ctx.bl_output = fort_out + '\n' + bench_out`；`ctx.bl_fail_details =
  bench.extract_fail_details(bench_out, bench_ok)`（`311-313`）；
- 否则（已有 PASS 集）：`build.build_and_bench(ctx)`（`318-319`）。

两条路径都 `log.write_log(ctx.log_dir/'baseline.log', ctx.bl_output)`（`320`）。

`bl_classify`（`325-341`）用 `count.BenchCounts.parse(ctx.bl_output)` 得 `bc`，
然后 `ctx.bl_status = decision.classify(ctx.bl_ok, ctx.bl_fail_details, bc)`（`333-334`）。
注释（`329-332`）云云：必须从 fail_details + 构建状态判定，而不是数输出里的标记，
否则一个根本没跑的基准（无 FAIL/CRASH/TIMEOUT 行）会解析成全零并被判 PASS；
**代码证实了这一点**：`decision.classify`（`decision.py:45-54`）确实先看 `build_ok`，
再看 `fail_details`，从不数输出标记。

`bl_apply`（`345-374`）：

- `status != PASS` → 打印并 `ABORT`（`352-355`）；**baseline 不做自动修复**
  （`stem_apply_fail` 才修，注释在 `346-350`）；
- `ctx.advance == 0` → `EXIT`（`358-361`）；
- `decision.advance_next(stem_status, build_curr, dep_order, deps)` 返回 falsy
  （没有可推进的 TODO）→ `_mark_unconvertible(ctx)`、打印、`ctx.save()`、`EXIT`（`362-370`）；
- 否则 `ctx.save()`；`ctx.use_latest` 为真则 `_copy_curr_to_latest(ctx)`；
  返回 `NEXT`（`371-374`）。

`advance_next`（`decision.py:72-81`）把第一个就绪 TODO 标 WIP、删其陈旧对象、
返回 key；`_remove_stem_objects`（`decision.py:84-102`）按 **名称** 在 build 树里
`rglob` 删除（注释 `90-92` 云云：旧版按 NASTRAN-95 的 `build_curr/<dir>/<stem>.o`
拼路径，在 flat 构建下路径不存在且被 `missing_ok` 吞掉）。

### 4.4 阶段 C：单 stem 迭代（一个 cycle）

`stem` 分支的 body（`edd_mods.py:663-670`），逐模块：

| # | 模块 | 签名 | 职责 | 行号 |
|---|---|---|---|---|
| 1 | `stem_select` | `(ctx) -> str` | 选下一个 stem，或 EXIT | `465-481` |
| 2 | `stem_mark_wip` | `(ctx) -> str` | 首次进入则置 WIP、清零 fix 计数 | `485-497` |
| 3 | `stem_reconcile_setup` | `(ctx) -> str` | 按 strategy 准备 build_curr | `501-520` |
| 4 | `stem_build_bench` | `(ctx) -> str` | `build.build_and_bench`，写 stem 日志 | `524-530` |
| 5 | `stem_classify` | `(ctx) -> str` | 分类并打印结论 | `534-539` |
| 6a | `stem_apply_pass` | `(ctx) -> str` | 置 PASS、推进、save、发事件 | `543-557` |
| 6b | `stem_apply_fail` | `(ctx) -> str` | 落失败、清产物、可选 fix | `561-599` |
| 7 | `stem_exit_check` | `(ctx) -> str` | 决定继续还是停止 | `603-608` |

**1. `stem_select`**（`465-481`）：

- 若 `ctx.advance` 非空且 `ctx.n_processed >= ctx.advance` → 打印并 `EXIT`（`466-469`）；
- `key = decision.select_next_stem(stem_status, dep_order, deps)`（`470-474`）；
- `key is None` → `_mark_unconvertible(ctx)` 并 `EXIT`（`475-477`）；
- 否则设 `ctx.key`、`ctx.stem = Path(key.split('/',1)[1]).stem`、`ctx.baseline = False`，
  返回 `NEXT`（`478-481`）。

`select_next_stem` → `_eligible_key(..., include_wip=True, allow_fallback=True)`
（`decision.py:33-42`）。`_eligible_key`（`decision.py:13-30`）的规则：

- 按 `dep_order`（无则 `list(stem_status)`）遍历；
- **F2C_FAIL 永不自动重试**（`21-22`）；
- 状态是 TODO（或 WIP 且 `include_wip`）且 `deps.producer_ready(s, stem_status)`
  为真 → 返回它（`23-26`）；
- 否则记下第一个 BUILD_FAIL 作为 fallback（`27-29`）；
- 最后返回 fallback 或 `None`（`30`）。

**2. `stem_mark_wip`**（`485-497`）：`old = stem_status[key]`；
`ctx.stem_fresh_wip = old in (TODO, BUILD_FAIL)`（`487`）；若是新进入的，
置 WIP 并 `ctx.fix_attempts[key] = 0`、`ctx.save()`（`488-491`）；
最后打印 `[状态] key (n_cpp cpp, n_f f)`（`492-497`），其中 `pass_wip = ctx.pass_wip_set()`
（`context.py:98-100`，返回 PASS/WIP 集合）。

**3. `stem_reconcile_setup`**（`501-520`）：

- `reconcile.ensure_current(ctx)`（`502`）；
- `strategy == 'clean'` → `rmtree(build_curr)`（`503-507`）；
- `ctx.use_latest and build_latest.exists() and not build_curr.exists()` →
  `copytree(latest → curr, symlinks=True)`（`508-513`）；
- `mkdir` + `_setup_build_dir`（`514-516`）；
- 若是新进入的 WIP：删 `build_curr/<subdir>/<stem>.o`（`517-519`，`missing_ok=True`）。

**4. `stem_build_bench`**（`524-530`）：`log.reset_step_ts()`；
`ctx.build_ok, ctx.output, ctx.fail_details, ctx.bench_elapsed =
build.build_and_bench(ctx, keep_going=False)`（`526-527`）；
`ctx.log_path = build.write_stem_log(ctx, ctx.key, ctx.output)`（`528`）；
`ctx.n_processed += 1`（`529`）。

**5. `stem_classify`**（`534-539`）：`bc = count.BenchCounts.parse(ctx.output)`；
`ctx.stem_result = decision.classify(ctx.build_ok, ctx.fail_details, bc)`；
调 `_print_result(...)`（在 `stem.py:23-38`，负责 build OK / benchmark tag /
`验证结论` 行）。

**6a. `stem_apply_pass`**（`543-557`）：置 `stem_status[key] = PASS`（`544`）；
`advance_next(...)` 预推进下一个（`545-549`）；`ctx.save()`（`550`）；
打印 `key → PASS` 与统计（`551-553`）；`_progress_stem(ctx)`（`554`）；
`ctx.use_latest` 则同步 latest（`555-556`）。

**6b. `stem_apply_fail`**（`561-599`）是最复杂的分支：

1. `subdir = key.split('/',1)[0]`；`stem_status[key] = ctx.stem_result`（`563-564`）；
2. **清产物**：删 `build_curr/<subdir>/<stem>.cpp|.h|.o`（`565-567`）——
   这就是「失败回退到 Fortran」；
3. `ctx.save()`；`ctx.stem_retry = False`；打印 `key → 状态 — fail_details[:60]`（`568-573`）；
4. **若 `ctx.fix` 且状态在 `ctx.tuning.fix_trigger_states`**（`574`）：
   - `ctx.fail_status = status`；`_run_fix(ctx)`（`575-576`，定义在 `377-387`）；
   - `fix_outcome == 'giveup'` → 打印、`advance_next`、`ctx.save()`（`577-584`）；
   - `fix_outcome == 'retry'` → `ctx.stem_retry = True`（`585-586`，外层重跑该 stem）；
   - `'done'` → stem 保持 WIP，外层重跑（注释 `587`）；
5. 否则 `advance_next` + `save`（`588-594`）；
6. `_progress_stem(ctx)`（`598`）。

`_run_fix`（`377-387`）：把 `ctx.fix_outcome` 先置 `'retry'`；`run_flow(ctx, fix_flow(ctx))`；
若信号是 `ABORT` 则置 `'giveup'`；返回信号。**注意 fix_flow 的返回值被丢弃**
（`384-387`），只有 `ctx.fix_outcome` 被 `stem_apply_fail` 读。

**7. `stem_exit_check`**（`603-608`）：

```
if getattr(ctx, 'stem_retry', False):      # 606
    return NEXT                            # 607  fix 要求重试 → 继续
return NEXT if ctx.keep_going else EXIT    # 608  否则按 -k
```

即：**没有 `-k` 时，每处理完一个 stem 就退出**（一次调用只推进一个 stem）；
有 `-k` 才连续推进。

### 4.5 阶段 D：收尾

`edd_summary`（`612-631`）：数 PASS / FAIL / total，打印
`EDD loop complete: PASS n, n FAIL, total`；若 `build_latest` 存在则打印其路径；
最后发一个 `{'type':'report','pass':..,'fail':..,'total':..}` 的 web 事件
（`621-630`，异常被吞，仅观测用途）。

`_mark_unconvertible`（`444-461`）在两个地方被调用（`bl_apply:367`、`stem_select:476`）：
调 `decision.unconvertible_producers(stem_status, deps)`，
若标记了则 `ctx.save()` 并列出。`unconvertible_producers`（`decision.py:105-144`）：
一个 TODO 的 MODULE producer，当它所有 consumer 都已 **terminal**
（`StemState.is_terminal()`，`state.py:38-40`：PASS 或任一失败）且**并非全 PASS** 时，
置为 `F2C_FAIL`。

### 4.6 cycle 的概念

代码里**没有名为 `cycle` 的变量或计数器**。一个「cycle」在语义上等于
`edd_loop` 循环体的一次执行，即「baseline 阶段」或「一次 stem 迭代」。
进入下一 cycle 的判定完全靠 `is_baseline()`：
- `bl_apply` 的成功路径调 `advance_next` 把一个 TODO 变 WIP，下一次循环
  `is_baseline()` 即为假 → 走 stem 分支；
- `stem_apply_pass` / `stem_apply_fail` 也调 `advance_next`，
  保证总有「下一个 WIP」被预置，除非没有 TODO 了（则 `stem_select` 返回 EXIT）。

**因此「cycle 开始 → 取下一 stem → flip → build → benchmark → 判定 → 晋级/回退」
这一串，代码里的落点是**：

| 任务描述的说法 | 代码落点 | 行号 |
|---|---|---|
| cycle 开始 | `edd_loop` 循环体一次执行 | `edd_mods.py:655-672` |
| 取下一 stem | `stem_select` → `decision.select_next_stem` | `465-481` / `decision.py:33-42` |
| flip（切到 C++） | 状态置 WIP/PASS + `build_and_bench` 按状态生成构建 | `485-497` + `build.py:67-102` |
| build | `build_and_bench` → `builder._build_mixed` | `build.py:98-102` |
| benchmark | `bench.run_benchmark_suite` | `build.py:133-135` |
| 判定 PASS/FAIL | `stem_classify` → `decision.classify` | `534-539` / `decision.py:45-54` |
| on PASS 晋级 | `stem_apply_pass` | `543-557` |
| on FAIL 回退 | `stem_apply_fail`（删 .cpp/.h/.o） | `561-599` |

**PASS+WIP 走 .cpp，其它走 .f** 这条构建契约的权威定义在
`flip.CONVERTED_STATES = ('PASS', 'WIP')`（`flip.py:26`），被
`flip.select`（`flip.py:157-192`）与 `flip.reconcile_state`（`flip.py:90-134`）使用。

---

## 5. `runner.py` —— 测试执行后端（逐函数）

### 5.1 状态常量与结果对象

`RunStatus`（`runner.py:82-95`）枚举，取值即字符串：

| 值 | 含义（注释 `74-81`） |
|---|---|
| `PASS` | 通过 |
| `DIFF` | 运行了但输出不匹配 |
| `TIMEOUT` | 运行超时 |
| `BUILD_FAIL` | 基础设施级失败（cmake configure 等） |
| `CONVERT_FAIL` | 转换阶段未产出 artifact |
| `CPP_BUILD_FAIL` | C++ 可执行文件构建失败 |
| `FORTRAN_BUILD_FAIL` | Fortran 参考可执行文件构建失败 |
| `SKIP` | 黑名单跳过 |
| `NOT_FOUND` | 测试不存在 |

模块级常量回兼容别名在 `runner.py:99-102` 与 `117-121`。

`RunResult`（`runner.py:127-150`）：字段 `test, fc, int8, status, elapsed=0.0, detail=''`；
`config` property（`137-138`）返回 `f"{'i8' if int8 else 'i4'}_{fc}"`；
`to_dict` / `from_dict`（`140-150`）。

`CONFIGS`（`runner.py:123-124`）= `[('gfortran',False),('gfortran',True),
('ifort',False),('ifort',True)]` —— 固定四配置。

### 5.2 发现与分类

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `compiler_short` | `(fc) -> str` | `Path(fc).stem` | `162-163` |
| `find_source` | `(name) -> Path\|None` | 跨目录找**第一个** Fortran 源 | `166-184` |
| `find_sources` | `(name) -> list[Path]` | 找**全部**源（多文件测试/指纹用） | `187-220` |
| `skill_test_dirs` | `() -> list[Path]` | 每个 `.github/skills/*/tests/` | `223-228` |
| `pytest_test_dirs` | `() -> list[Path]` | `[UNIT_DIR, *skill_test_dirs()]` | `231-238` |
| `runtime_test_file` | `(name) -> Path\|None` | `tests/runtime/<name>.cpp` | `241-250` |
| `pytest_test_file` | `(name) -> Path\|None` | 在 pytest 目录里找 `<name>.py` | `253-263` |
| `discover_tests` | `() -> list[str]` | 汇总六类测试名 | `266-305` |
| `classify_test` | `(name) -> str` | 判定 kind（顺序见下） | `325-361` |
| `is_codegen_check` | `(name) -> bool` | `classify_test == KIND_CODEGEN_CHECK` | `364-367` |
| `has_fortran_reference` | `(name) -> bool` | 非 codegen_check、非 runtime | `370-380` |
| `load_blacklist` | `() -> dict[str,set]` | 读 `tests/blacklist.json`，`common` 折进两组 | `383-401` |
| `intel_env` | `() -> dict` | 若存在 `/opt/intel/oneapi/setvars.sh` 则加载其 env | `404-415` |
| `txt_path` | `(name,fc_short,int8) -> Path` | Fortran 输出缓存路径 | `418-419` |

`classify_test` 的判定顺序（`runner.py:339-361`，注释 `327-331` 与代码一致）：
pytest 文件 → unit；runtime `.cpp` → runtime；`CODEGEN_CHECK_DIR` 下的 `.f` →
codegen_check；`MULTI_CHECK_DIR/<name>/f2c_check.txt` → codegen_check；
源文件正文含 `CODEGEN_CHECK` → codegen_check；`e2e_gen/<name>/gen.py` → e2e_gen；
`e2e_multi/<name>/CMakeLists.txt` 存在时，若其中**没有** `alforce_add_convert`
字符串 → `custom`，否则 `e2e_multi`；兜底 `e2e_single`。

`load_blacklist`（`383-401`）：读 JSON，`common` 组复制进 `gfortran` 与 `ifort` 两组
（`397-400`），同时保留 `common` 键本身。

`discover_tests`（`266-305`）收集：`SINGLE_DIR`/`CODEGEN_CHECK_DIR` 下的
Fortran 后缀文件 stem；`MULTI_DIR` 下含 `CMakeLists.txt` 的子目录名；
`MULTI_CHECK_DIR` 下含 `f2c_check.txt` 的子目录名；`GEN_DIR_TESTS` 下同时含
`gen.py` 与 `check.py` 的子目录名；pytest 目录下 `test_*.py`（排除 `conftest.py`）
的 stem；`RUNTIME_DIR` 下 `*.cpp` 的 stem。

### 5.3 `run_config` —— 单配置三阶段（`runner.py:486-1099`）

这是 `runner.py` 的主体（约 613 行）。签名
`run_config(fc, int8, selected, jobs=None, mode='release', cc='g++', on_result=None)`
（`486-489`）。docstring 声明三阶段（`500-510`）：A 转换、B 结果缓存、C 编译+运行。
逐段：

**(0) 前置筛选（`534-566`）**：
- `jobs = _resolve_jobs(jobs)`（`534`）；
- `blacklist = load_blacklist()`，`bl = blacklist.get(fc_short, set())`（`537-538`）；
- `all_tests = discover_tests()`；`missing` = 不在已知集合的 → `NOT_FOUND`（`541-550`）；
- 在 `bl` 里的 → `SKIP`（`551-555`）；
- kind 属于 `PYTEST_KINDS` 的 → `SKIP` 并带 detail
  `'pytest test (run once, not per config)'`（`558-563`）；
- `active` 为空则直接返回（`565-566`）。

**(1) cmake configure（`568-648`）**：
- `build_env = intel_env()`（`568`）；`_bt` 映射 debug→Debug、release→Release（`569-570`）；
- 组 `cfg_cmd`（`573-582`）：`cmake -G Ninja -S tests -B build_dir`、
  `CMAKE_BUILD_TYPE`、`FC_COMPILER`、`CMAKE_Fortran_COMPILER`、`CMAKE_CXX_COMPILER`、
  `INT8`、`CMAKE_SUPPRESS_REGENERATION=ON`；
- int8 时追加 `-DREAL8=ON` 与 `-DGFORTRAN_DP8=ON`（`583-591`）；
- **配置指纹** `cfg_fp = '\x00'.join(cfg_cmd + _cmake_source_fp())`（`610`）；
  写进 `build_dir/.cmake_config.fp`（`612`）；
- 跳过条件：`cache_ok and fp_file.exists() and fp_file.read_text()==cfg_fp`（`615-616`）；
  旧目录无指纹文件则信任并补写（`617-624`）；否则重跑 cmake，失败则对
  `active` 全体产出 `BUILD_FAIL`（`625-641`）；
- `_prune_gen_dirs(build_dir, set(active))`（`648`，定义 `1416-1427`）。

**(2) 转换 Phase A（`650-780`）**：
- `todo = active 去掉 bl`（`652`）；
- 分流：`custom`（KIND_CUSTOM）、`runtime_todo`（KIND_RUNTIME）、
  `std_todo`（其余）三类（`670-673`）；
- `ninja_targets = _ninja_targets(build_dir, build_env)`（`680`，定义 `1355-1372`，
  跑 `ninja -t targets all`）；`conv_targets` = 存在 `f2c_<t>_convert` 的 std 测试
  （`681-683`）；
- 跑 `ninja -k 0 [-j jobs] <convert targets>`（`705-719`），`on_line` 里用
  正则 `\[f2c\]\s+(\S+)` 捕获当前 stem 更新进度条（`710-716`）；
- `converted` = `gen/<t>/` 下有 `.cpp` 或 `.h` 的目标（`730-732`）；
- **转换失败重试一次、串行**：`ninja -k 0 -j 1` 重跑失败者（`736-746`）；
- 仍失败者 → `CONVERT_FAIL`，detail 带 `_convert_error` 摘录（`747-754`），
  并**删除其陈旧的 `gen/<t>/*.cpp|*.h`**（`755-771`，注释 `755-761` 云云：防止
  下次误报 BUILD_FAIL）；
- `fortran_ref` = 转换失败但仍能建 Fortran 参考的目标（`776-777`）——
  这是「测试质量闸」：转换失败也要把 Fortran 参考建起来跑通，证明 Fortran 本身合法；
- `_drop_module_dirs(build_dir)`（`778`，定义 `1403-1413`）。

**(3) 结果缓存 Phase B（`781-817`）**：
- 对每个 `converted`：**codegen_check 永不走缓存**（`793`），其余查 `_load_cached`
  （定义 `1781-1791`）；命中入 `cached` 并流式回调（`794-797`），否则入 `to_build`（`799`）；
- 若无 `to_build` 且无 `fortran_ref`/`custom`/`runtime_todo` → 打印
  `cache: all N tests fresh`，把 `cached` 加进 `results`，`_emit_phases()`，**提前返回**
  （`804-811`）；
- 否则 `results.extend(cached)`（`817`）。

**(4) 编译 Phase C（`819-926`）**：
- `phase_c = to_build + custom + runtime_todo`（`826`）；
- `cached_tests = _fortran_cache(phase_c + fortran_ref, ...)`（`827`，定义 `1375-1400`）；
- `targets` = Fortran 目标（非缓存、非 codegen_check）+ C++ 目标 + fortran_ref（`828-834`）；
- `_build_with_victim_requeue(...)`（`864-866`，定义 `1245-1315`，见 5.5）；
- 批次里失败的**逐 target 上报 `BUILD_FAIL`**（`878-884`，注释 `871-877`：按 target
  而非 test 记账，否则 Fortran 参考失败会被误记到 C++ target 头上）；
- **按 artifact 存在性判成功**：`ok_targets` 由 `_target_label` + 文件存在 +
  不在 `build_failed_live` 共同决定（`897-908`）；
- 失败分两类：`cpp_failed`（label `C++`）、`fortran_failed`（label `Fortran`）（`913-916`）。

**(5) 剪枝与 ctest（`920-1032`）**：
- `_prune_stale_fortran_cache(...)`（`924-925`，定义 `1430-1460`）；
- `runnable = [t for t in phase_c if t not in to_build or t not in broken_build]`
  （`939-940`）——注意 `broken_build = cpp_failed | fortran_failed`（`933`）；
- 跑 `ctest --test-dir build_dir [-j jobs] -R <pattern>`（`952-956`），
  `pattern` 是 `^name$` 的 `|` 连接（`952`）；
- `on_line`（`959-1021`）逐行解析 ctest 输出，按 seal 文本分流：

| 输出含 | 归类 | 结果 | 行号 |
|---|---|---|---|
| `***Failed` | `diffed` | `DIFF`（runtime 则是 `'runtime probe assertions failed'`） | `978-988` |
| `***Timeout` | `timed_out` | `TIMEOUT` | `989-991` |
| `***Not Run` | `not_run` | `BUILD_FAIL` detail `'ctest not run'` | `992-1001` |
| ` Passed ` | `passed` | `PASS` | `1002-1004` |
| 其它 seal | `failed_other[name]=tail` | `BUILD_FAIL` detail 为该 seal 文本 | `1005-1019` |

**(6) 组装结果（`1033-1098`）**：对 `phase_c` 里每个 test，按优先级判定状态：

```
to_build & cpp_failed      → CPP_BUILD_FAIL
to_build & fortran_failed  → FORTRAN_BUILD_FAIL
in build_failed_live (任一 target) → BUILD_FAIL
in ctest_seen:
  timed_out → TIMEOUT ; diffed → DIFF ; not_run → BUILD_FAIL
  failed_other → BUILD_FAIL ; passed → PASS
  else       → BUILD_FAIL 'ctest reported no verdict'
timed_out  → TIMEOUT ; diffed → DIFF ; passed → PASS
is_codegen_check → BUILD_FAIL 'codegen-check CHECK did not run'
KIND_RUNTIME     → BUILD_FAIL 'runtime probe ctest did not run'
else             → BUILD_FAIL 'no artifact'
```
（`1039-1089`）。**核心不变式：一个无法解释的判词一律记为失败，绝不默认 PASS**
（注释 `1064-1068`、`1076-1082`、`1083-1087`，代码一致）。
最后每个结果都进 `results`（`1090-1092`），未流式回调过的再回调一次（`1093-1097`）。

### 5.4 `run_config` 的辅助函数

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `_results_for` | `(tests,fc,int8,status,detail)` | 批量造同状态结果 | `1102-1104` |
| `_target_label` | `(t,fc_short) -> (label,name)` | `f2c_*_convert`→`('f2c',name)`；`f2c_*_cpp`→`('C++',name)`；否则 `('Fortran',name)` | `1107-1112` |
| `_ninja_targets` | `(build_dir,build_env) -> set` | `ninja -t targets all` 解析出的目标名集 | `1355-1372` |
| `_convert_error` | `(test,*logs) -> str` | 从日志里抽该 test 的错误摘录（≤220 字符） | `1338-1352` |
| `_artifact_present` | `(build_dir,target,fc_short) -> bool` | 该 target 的产物是否存在 | `1318-1335` |
| `_fortran_cache` | `(todo,fc_short,int8) -> set` | 缓存比所有源新且内容无 `_BAD_CACHE_PATTERNS` 的测试 | `1375-1400` |
| `_drop_module_dirs` | `(build_dir)` | 删 `gen/*/modules` | `1403-1413` |
| `_prune_gen_dirs` | `(build_dir,keep)` | 删不在 keep 的 `gen/<t>` | `1416-1427` |
| `_prune_stale_fortran_cache` | `(...)` | diff 前删陈旧/中毒的 Fortran 输出缓存 | `1430-1460` |
| `_cmake` | `(cmd,env,log_path,cwd=ROOT,on_line=None,append=False)` | 跑子进程、tee 到日志、返回 `(rc,lines)` | `1193-1225` |

`_cmake` 是所有外部命令的唯一出口（注释 `1198-1199` 与代码一致），
因此**内存 cgroup 在这里施加**（`1213` 调 `_mem_capped(cmd)`）。

### 5.5 资源上限与 victim requeue

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `_mem_budget_bytes` | `(configs=1) -> int` | 由 `/proc/meminfo` 的 `MemAvailable` 推预算：`avail*0.8//configs`，夹在 `[1G,32G]` | `1139-1158` |
| `_systemd_run_available` | `() -> bool` | 探测一次 `systemd-run --user --scope` 可用性 | `1161-1172` |
| `_mem_capped` | `(cmd) -> list` | 无预算或无 cgroup 支持则原样；否则包一层 `systemd-run ... MemoryMax=<budget> MemorySwapMax=0` | `1175-1190` |
| `_cgroup_kill` | `(rc) -> bool` | `rc==137 and 有预算 and systemd 可用` | `1228-1242` |
| `_build_with_victim_requeue` | `(cmd_for,env,log_path,cwd,jobs,targets,fc_short='',on_line=None,is_victim=None) -> set` | 见下 | `1245-1315` |

`_build_with_victim_requeue` 是**重试/OOM 的核心**（见第 12 章）：
先把整批按请求并行度跑一次（`1295`）；失败集合来自两处——`FAILED:` 行里提到的
target（`1287-1291`）与产物缺失（`1298-1299`）；若 `is_victim` 给定则过滤（`1300-1301`）；
无失败直接返回空集（`1302-1303`）；**对每个失败 target 单独以 `-j 1` 重跑一次**
（`1305-1314`），仍失败（`rc!=0` 或产物仍缺失）才留在返回集里。
设计要点（注释 `1258-1273`）：**不检测 OOM**，用「单独跑一次的结果」区分
内存压力杀 vs 真实错误。

`_MEM_BUDGET` 全局量（`1133`）在 `_run_configs` 里按并发配置数设定（`1610-1611`）。

### 5.6 聚合 API

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `_run_unit_test` | `(name,timeout=300) -> RunResult` | 跑 `pytest <file> -q`，rc==0 → PASS 否则 BUILD_FAIL | `1464-1480` |
| `run_all` | `(tests=None,fc=None,int8=None,jobs=None,mode='release',cc='g++',on_result=None) -> list` | 顶层：unit 走 pytest，其余按配置分派 | `1483-1561` |
| `_report_phase_times` | `(phase,total)` | 打印顺序阶段耗时 | `1564-1578` |
| `_run_config_worker` | `(cfg,tests,jobs_per,mode,cc) -> list` | 可 pickle 的进程池 worker | `1581-1585` |
| `_run_configs` | `(configs,tests,jobs,mode,cc,on_result=None,_executor=None)` | 4 配置进程池并行 | `1588-1634` |

`run_all` 的分派（`1521-1553`）：`unit_tests` 单独跑（`1536-1544`）；
`build_tests` 组出 `configs`（`fc=None → ['ifort','gfortran']`，
`int8=None → [False,True]`，`1547-1550`）交给 `_run_configs`。

`_run_configs`（`1588-1634`）：设 `_MEM_BUDGET = _mem_budget_bytes(len(configs))`（`1610-1611`）；
单配置直接跑（`1619-1620`）；多配置用 `ProcessPoolExecutor`（默认）或注入的
`_executor`，按 config 顺序折叠结果（`1621-1630`）。注释 `1598-1604` 云云：
进程池隔离模块级指纹缓存（`_COMPILER_ID`/`_RUNTIME_FP`/`_FINGERPRINT_CACHE`），
线程池会竞争；这一说法与代码一致（这些是模块级全局，pool worker 各有一份）。

### 5.7 指纹缓存（结果缓存）

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `_md5_text` / `_md5_files` | `(text)/(paths) -> str` | 内容 md5 | `1658-1672` |
| `compiler_id` | `() -> str` | `g++ --version` 首行 md5（memoized） | `1675-1686` |
| `_runtime_fp` | `() -> str` | `src/runtime/*.h` 内容 md5（memoized） | `1689-1695` |
| `_gen_artifacts` | `(build_dir,name) -> list` | `gen/<name>/` 下 `.cpp/.h/.hpp` | `1698-1704` |
| `_cpp_set_fingerprint` | `(test,fc,int8) -> str` | 源 md5 + 产物集 md5 + runtime + 编译器 + cmake 源指纹；无产物 → `'MISSING-ARTIFACTS'` | `1707-1736` |
| `_src_dependent_fingerprint` | `(src) -> str` | 源内容 md5 + `src/**/*.py` 与 `src/runtime/*.h` 最新 mtime | `1739-1755` |
| `_unit_fingerprint` | `(name) -> str` | 上者对 pytest 文件 | `1758-1759` |
| `_fingerprint` | `(test,fc='gfortran',int8=False) -> str` | 按 kind 分派 | `1762-1778` |
| `_load_cached` | `(test,fc,int8) -> RunResult\|None` | 指纹匹配则返回一个 PASS | `1781-1791` |
| `_load_fingerprint` | `(test,cfg) -> str\|None` | 读 `0_fingerprints.yaml`，进程内缓存 `(path,mtime,size)→data` | `1800-1820` |
| `cached_results` | `() -> list[RunResult]` | yaml 里全部 PASS | `1823-1836` |
| `_split_config` | `(cfg) -> (bool,str)` | `'i4_gfortran'` → `(False,'gfortran')` | `1839-1842` |
| `save_results` | `(results,results_dir=None) -> None` | 只持久化 PASS；非 PASS 从表中移除 | `1845-1885` |
| `aggregate_failures` | `(results) -> dict` | 按 test 分组失败，映射到 todo_v2 词汇 | `1888-1908` |

`_cmake_source_fp`（`runner.py:428-460`）：对 `tests/*.txt`、
`tests/cmake/*.cmake`、`tests/cmake/*.py`、`tests/e2e_gen/**/*.py` 的
**文件名 + 内容** 求 sha256，memoized 在 `_CMAKE_SOURCE_FP`（`1655`）。

`RESULTS_YAML = tests/cache/0_fingerprints.yaml`（`runner.py:71`）。
格式（从 `tests/cache/0_fingerprints.yaml` 实测）：顶层是
`{test: {config: fingerprint}}`，如
`2int: {i4_gfortran: "…|…", i4_ifort: "…"}`。

`aggregate_failures` 的失败严重度排序（`runner.py:1897-1899`）：
`CONVERT_FAIL:6 > CPP_BUILD_FAIL:5 > FORTRAN_BUILD_FAIL:4 > BUILD_FAIL:3 >
DIFF:2 > TIMEOUT:1`；未知为 0（`1905`）。

### 5.8 字节缓存与中毒模式

`_BAD_CACHE_PATTERNS`（`runner.py:109-116`）：`'Cannot open file'`、
`'Fortran runtime error'`、`'forrtl:'`、`'severe ('`、`'Error termination'`、
`'file not found'`。注释 `104-108` 云云：与 `scripts_v2/util/f2c_diff.py` 保持一致。
**代码证实**这些模式被 `_fortran_cache`（`1397`）与 `_prune_stale_fortran_cache`
（`1458`）使用。

---

## 6. 其余三个 flow

### 6.1 `tdd_mods.py` —— TDD 修复 flow

`tdd_flow(args)`（`tdd_mods.py:498-529`）返回：

```
[ 'todo_parse',
  {'loop':'entry_loop', 'cond': has_open_entry, 'max_iter': args.max_iterations,
   'body': [
     'todo_next_entry', 'agent_tdd_task', 'check_report_contract',
     'check_git_guard',
     {'branch':'verify_kind','selector':entry_kind,
      'cases':{'unit':['unit_pytest'],'default':['verify_regression']}},
     'verify_full_regression', 'commit_src', 'commit_gap_variant']} ]
```

**循环唯一终止条件是 todo 表无 open 条目**（`has_open_entry`，`82-90`，
每次重读 `ctx.todo_path`，无快照）。

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `_dispatchable_open` | `(entries) -> Entry\|None` | 筛出可派发的 open 条目 | `23-74` |
| `_compiler` | `(cfg) -> str` | `'i4_gfortran'` → `'gfortran'` | `77-79` |
| `has_open_entry` | `(ctx) -> bool` | 循环条件 | `82-90` |
| `focus_still_open` | `(ctx) -> bool` | focus 模式条件 | `93-101` |
| `entry_kind` | `(ctx) -> str` | `'unit'` 或 `'default'` | `104-105` |
| `todo_parse` | `(ctx) -> str` | 解析校验，坏格式 ABORT | `110-118` |
| `todo_next_entry` | `(ctx) -> str` | 取首个可派发条目；`requirement` 则 EXIT | `122-135` |
| `todo_focus_entry` | `(ctx) -> str` | 取 `--entry` 指定条目 | `139-152` |
| `agent_tdd_task` | `(ctx) -> str` | 记录 `head_before`，跑 agent | `156-169` |
| `_retry_reopen` | `(ctx) -> str` | 强制重开条目并返回 RETRY | `172-187` |
| `check_report_contract` | `(ctx) -> str` | 校验报告契约，`need_help` 走修复分支 | `191-340` |
| `check_git_guard` | `(ctx) -> str` | git 守卫 | `344-411` |
| `unit_pytest` | `(ctx) -> str` | 跑 unit 测试 | `415-426` |
| `verify_regression` | `(ctx) -> str` | 4 配置回归 | `430-433` |
| `verify_full_regression` | `(ctx) -> str` | 全量套件 + 同步 todo | `437-446` |
| `commit_src` | `(ctx) -> str` | 提交 src/，删报告 | `450-466` |
| `commit_gap_variant` | `(ctx) -> str` | 提交新增的变体测试 | `470-494` |

`_dispatchable_open` 的排除规则（`23-74`，注释 `23-45` 与代码一致）：
`status=='open'`、`fail_type != FORTRAN_BUILD_FAIL`、
且（非 managed kind 或 测试存在）。**黑名单判定是按配置的**（`56-73`）：
把每个 config 映射到其编译器组，只有当**所有**剩余失败配置都被各自编译器黑名单
覆盖时才跳过；否则派发。

`check_report_contract` 的三条主分支：
- 有 errs 且是「`fixed` + 空 files_changed」→ 置 `ctx.verify_only=True` 继续（`207-212`）；
- `conclusion == 'need_help'`（`217-334`）：若 src/ 有真实改动则先 commit 保住修复
  （`256-271`），回滚 fixer 留下的 tests/ 改动（`274-280`），派发 repair-test-case
  skill agent（`281-313`）；`src_fixed` 为真则 `NEXT`（`314-325`），否则 `RETRY`（`334`）；
- `conclusion != 'fixed'` → `_retry_reopen`（`335-338`）；其余 `ctx.report = rep` → NEXT（`339-340`）。

`check_git_guard`（`344-411`）：`need_help_src_fixed` 或 `verify_only` 直接 NEXT（`350-357`）；
否则 `git_guard_check`（`tdd.py:43-65`）返回 errs；有 errs 时回滚被改/删的 tests/
（`366-371`）；**hard 错误**（`no src/ changes found` 或 `agent made a git commit`）
不自愈：若条目已被增量同步标 done 则正常结束（`390-395`），否则回滚 src/ 并 `EXIT`（`396-409`）；
其余 errs → `_retry_reopen`（`410`）。

### 6.2 `error_to_test_mods.py` —— `--fix` 子流程

`fix_flow(ctx)`（`error_to_test_mods.py:480-506`）返回：

```
[ 'et_ctx_prepare',
  {'loop':'extract_loop','cond':not_et_done,'max_iter':ctx.tuning.max_verify_retries,
   'body':['et_agent','et_verify_a','et_collect_tests','et_verify_structure',
           'et_verify_fortran_safe','et_verify_fails','et_commit']},
  'et_check_extracted','et_tdd','et_verify_tdd','edd_reconvert','stem_keep_wip' ]
```

| 函数 | 职责 | 行号 |
|---|---|---|
| `not_et_done` | 循环条件 | `26-27` |
| `gap_prefix` | 恒返回 `'gap_'` | `30-38` |
| `gap_commit_message` | 由测试名推提交信息 | `41-51` |
| `et_ctx_prepare` | 尝试计数、快照、上下文 | `87-110` |
| `et_agent` | 跑 error-to-test agent | `114-144` |
| `et_verify_a` | 保护路径校验（含 un-commit） | `148-233` |
| `et_collect_tests` | 收集 untracked 测试并分类 | `237-257` |
| `et_verify_structure` | 结构校验（e2e_multi 需两文件） | `261-274` |
| `et_verify_fortran_safe` | 拒绝含 `/*` 的 Fortran 源 | `278-298` |
| `et_verify_fails` | 必须 FAIL + Fortran 参考可跑 | `302-327` |
| `et_commit` | 提交 gap 测试 + 注册 todo | `331-374` |
| `et_check_extracted` | 提取失败 → 保持 WIP、RETRY | `378-393` |
| `et_tdd` | 跑整个 tdd_loop | `397-408` |
| `et_verify_tdd` | tests/ 未动 + 条目 done | `412-436` |
| `edd_reconvert` | src/ 变了才重转 | `440-459` |
| `stem_keep_wip` | 保持 WIP，`fix_outcome='done'` | `463-473` |

`et_ctx_prepare`（`87-110`）：尝试数 `>= ctx.tuning.max_fix_attempts` → `giveup`（`91-97`）；
否则 `fix_attempts[key] += 1`，对 `src/` 做 mtime 快照（`99-101`），记录
`head_before`，重置 `et_done/verify_attempt/fix_outcome`（`102-105`），
`ctx.fail_summary` 取 `fail_details` 或 `fail_status`（`106`），
`ctx.src_file = _find_src_file(cfg, stem)`（`107`，`fix.py:46-67`，从计划的 `sources` 找）。

`et_verify_a` 的 un-commit 逻辑（`168-200`）：HEAD 变了且 `head_before` 是
当前 HEAD 的祖先，且新增 commit 的作者**并非全部**含 `/`（脚本作者形如
`{user}/{agent}`）→ `git_reset_mixed(root, head_before)` 撤销 agent 自己的提交。

**硬编码的 Fortran 预处理守卫**（`error_to_test_mods.py:64-65`）：
`_FORTRAN_CPP_UNSAFE = (b'/*',)`、`_FORTRAN_EXTS = ('.f', '.f90')`；
`et_verify_fortran_safe`（`278-298`）逐字节检查。注释 `54-63` 云云解释了
`gfortran -cpp` 把 `/*` 当 C 注释开头；代码只实现「查 `/*`、不查 `*/`」这一条。

### 6.3 `bisect_mods.py` —— 二分 flow

`bisect_flow(ctx)`（`bisect_mods.py:941-962`）：

```
[ 'edd_git_critical', 'bisect_ensure_origin', 'bisect_prepare',
  'bisect_all_cpp_probe',
  {'branch':'baseline','selector': λ:'resume' if ctx.args.resume else 'fresh',
   'cases':{'resume':['bisect_baseline'],'fresh':[]}},
  {'loop':'bisect_loop','cond':bisect_has_batch,
   'body':['bisect_layer_start','bisect_batch_build','bisect_batch_classify',
           'bisect_checkpoint']},
  'bisect_checkpoint','bisect_report','bisect_final_probe' ]
```

| 函数 | 职责 | 行号 |
|---|---|---|
| `bisect_has_batch` | 循环条件：`batch_queue` 或 `layer_queue` 非空 | `49-51` |
| `bisect_prepare` | 建索引、定 suspect 集、resume 恢复、建层队列 | `179-298` |
| `bisect_all_cpp_probe` | 全 C++ 试一次，绿则直接完成 | `302-360` |
| `bisect_batch_build` | 建一批（临时 PASS 集） | `364-410` |
| `bisect_batch_classify` | 绿→clean；红→细分/坏苹果 | `566-745` |
| `bisect_layer_start` | 把下一层提升为 DFS 批 | `749-782` |
| `bisect_checkpoint` | 写 `bisect_ckpt.json` | `786-796` |
| `bisect_report` | 打印坏苹果 | `800-816` |
| `bisect_final_probe` | 全 C++ 终检 | `820-874` |
| `bisect_ensure_origin` | 确保基准 origin 存在 | `879-890` |
| `bisect_baseline` | resume 时先验证 clean 基座 | `894-938` |

辅助函数：`_split`（`54-57`）、`_batch_stems_verified`（`60-92`）、
`_build_line_counts`（`95-102`）、`_effective_statuses`（`105-115`）、
`_save_state`（`118-122`）、`_emit_event`（`129-131`）、`_publish_web`（`134-137`）、
`_build_layer_queue`（`140-152`）、`_normalize_states`（`155-174`）、
`_fix_bad_stem`（`413-445`）、`_global_build_failure`（`448-489`）、
`_fallback_to_fortran`（`492-562`）。

关键分支：

- `bisect_batch_classify` 的 `passed` 判据：
  `build_ok and crash==0 and timeout==0 and diff==0 and not fail_details`（`570-571`）。
- **纯 TIMEOUT 重试一次**（`595-610`）：`timeout_only` 且
  `(batch,level)` 未重试过 → 重新入队、发 `timeout_retry` 事件、`NEXT`。
- **全局构建失败 → ABORT**（`618-633`）：`_global_build_failure`（`448-489`）
  用正则 `([A-Za-z0-9_.+-]+)\.(?:cpp|f90|…)` 抽出输出里提到的文件名，
  若与 batch 的 stem 集无交集，判定为全局错误，`ABORT`。
- **假 clean 守卫**（`640-648`）：`passed` 但 `_batch_stems_verified` 为假 → `ABORT`。
- 单 stem 失败时**按 `ctx.tuning.fix_trigger_states` 决定是否跑 fix**
  （`666-701`）；不修则 `_fallback_to_fortran` + 记 `F2C_FAIL`（`702-723`）。
- 多 stem 失败 → 深度优先细分成子批（`734-744`）。

---

## 7. `todo_v2.py`

### 7.1 枚举与数据结构

`TodoStatus`（`todo_v2.py:42-46`）：`OPEN='open'`、`DONE='done'`、`SKIP='skip'`。
`FailType`（`49-56`）：`OTHER='OTHER'`、`BUILD_FAIL='BUILD_FAIL'`、
`DIFF='DIFF'`、`UNIT='UNIT'`（**开放取值空间，未知一律 OTHER**，注释 `50-52`）。

`REQUIRED_FIELDS = ('id','kind')`（`59`）；
`VALID_STATUS = tuple(s.value for s in TodoStatus)`（`60`）；
`VALID_KIND = tuple(runner.ALL_KINDS) + ('requirement',)`（`65`）——
**kind 的唯一声明在 runner**（`runner.py:316-317` 的 `ALL_KINDS`）。

`Entry` dataclass（`todo_v2.py:72-84`）字段逐个：

| 字段 | 类型/默认 | 行号 |
|---|---|---|
| `id` | `str`（必填） | `74` |
| `status` | `TodoStatus = OPEN` | `75` |
| `kind` | `str = 'e2e_single'` | `76` |
| `stem` | `str = ''` | `77` |
| `test` | `str = ''` | `78` |
| `fail_type` | `FailType = OTHER` | `79` |
| `configs` | `list[str] = []` | `80` |
| `log_path` | `str = ''` | `81` |
| `created` | `str = ''` | `82` |
| `retries` | `int = 0` | `83` |
| `body` | `str = ''`（人类 prose，不解析） | `84` |

### 7.2 YAML 结构

**顶层是 list of single-key mapping**（`- open: [...]`、`- done: [...]`）而不是
`open: [...]` dict（`write`，`todo_v2.py:229-254`；注释 `230-236` 云云：编辑器只在
list 项上显示折叠箭头）。`parse` **两种布局都接受**（`170-198`）。

文件头（`write` 写，`247-250`）：

```
# ALForce 待办列表 (v2) — open: N  done: N  skip: N
# updated: <log.now_str()>
# generator: scripts_v2/test.py run
```

`_to_dict`（`87-121`）的省略规则：
- **不写 `status`** —— 分区即状态（`87-100` docstring；`parse` 在 `213-216` 强制
  禁止条目自带 `status`）；
- `test` 等于 `id` 时省略（`104-105`）；
- `fail_type`/`configs` **只为 open 条目写**（`106-112`）；
- `stem`/`log_path`/`created`/`retries`/`body` 非空才写（`102-121`）。

`parse`（`157-226`）的致命性校验（全部抛 `TodoFormatError`）：YAML 解析失败（`168-169`）、
section 非单键映射（`174-176`）、section 值非 list（`178-180`）、
缺 `id`/`kind`（`205-208`）、section 不在 `VALID_STATUS`（`209-212`）、
自带 `status`（`213-216`）、`kind` 不在 `VALID_KIND`（`217-220`）、重复 id（`221-224`）。

### 7.3 增删改与 id 规则

| 函数 | 签名 | 行为 | 行号 |
|---|---|---|---|
| `next_open` | `(entries) -> Entry\|None` | 第一个 open | `257-261` |
| `_update` | `(path,id,fn) -> None` | parse→按 id 改→write；找不到抛错 | `264-272` |
| `mark_done` | `(path,id)` | 置 done | `275-276` |
| `mark_skip` | `(path,id)` | 置 skip | `279-280` |
| `mark_reopen` | `(path,id)` | 置 open | `283-285` |
| `bump_retries` | `(path,id)` | `retries += 1` | `288-289` |
| `add_entry` | `(path,entry) -> bool` | id 已存在则不追加 | `292-299` |
| `upsert_entry` | `(path,entry)` | 同 id 覆盖，否则追加 | `302-322` |

**id 规则**：`et_commit` 里 `entry_id = first_test`，即 **id 必须等于真实测试名**
（`error_to_test_mods.py:361`，注释 `349-360` 云云：历史上曾在冲突时加后缀
`gap_foo_2`，但那个 id 不是真实套件名，增量同步按 id 过滤会丢弃它，
`et_verify_tdd` 也查不到）。`upsert_entry`（`todo_v2.py:302-322`）因此按 id 覆盖。

### 7.4 生成与同步

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `generate` | `(failures, unit_failures, existing=None) -> list[Entry]` | 从失败结果建条目表，保留 done 与人工条目 | `326-380` |
| `sync_with_results` | `(entries, results, known_tests, blacklist_tests) -> list[Entry]` | **全量重建**（`test.py run` 用） | `387-467` |
| `apply_incremental_results` | `(entries, results, known_tests, blacklist_tests) -> list[Entry]` | **部分合并**（单配置/部分 run 用） | `470-575` |

`MANAGED_KINDS = set(runner.ALL_KINDS)`（`todo_v2.py:384`）。

`sync_with_results`（`387-467`）：
- 先算 `outcome`：对每个 test，只看**真实**结果（排除 `SKIP`/`NOT_FOUND`，`415-416`）；
  任一非 PASS → `'open'`，否则 `'done'`（`419-420`）；
- managed 条目按 `test or id` 落入 `open/done/skip`（`428-456`）：
  有真实结果则设状态，`done` 清 `fail_type`/`configs`（`432-435`），
  `open` 记首个失败的 `status` 与失败 config（`437-445`）；
  无真实结果但在黑名单 → `skip`（`446-452`）；否则**丢弃条目**（测试已不存在，`453-454`）；
- 新增未见过 test（`458-465`）：黑名单 → `skip`，否则 `outcome.get(t,'open')`；
- 人工/未知 kind 条目原样附在末尾（`467`）。

`apply_incremental_results`（`470-575`）逐配置语义（注释 `473-497` 与代码一致）：
- `NOT_FOUND` 跳过（`505-506`）；
- `SKIP`：从 `configs` 移除该配置；若 `configs` 空且原为 open → `done`（`517-529`）；
- `PASS`：从 `configs` 移除；空则 `done` + 清 `fail_type`（`531-536`）；
- 其它：把配置加进 `configs`，**置 open**（连 done 也重开），`fail_type = r.status`（`537-550`）；
- 黑名单且本次无真实结果 → `skip`（`553-555`）；
- 丢弃磁盘上已不存在的 managed 条目（`557-562`）；
- 追加新发现的 test（`564-573`）。

### 7.5 与 tdd_loop 的关系

`verify.run_full_regression`（`verify.py:173-188`）跑全量、
`runner.save_results` 后调 `sync_todo_v2_from_results`（`verify.py:191-219`，
用 `sync_with_results`）。`test.py run` 走的是增量路径
`sync_todo_v2_incremental`（`verify.py:222-245`，用 `apply_incremental_results`）。
TDD flow 的 `verify_full_regression`（`tdd_mods.py:437-446`）调的就是前者，
**它不做判词，只跑 + 同步**，条目同步后的状态才是真相（注释 `438-443`）。

---

## 8. 状态持久化

### 8.1 `f2c_state.json`

文件名常量 `STATE_FILE = 'f2c_state.json'`（`state.py:66`），
路径 `ctx.target_dir / 'f2c_state.json'`（`context.py:35`）。

**schema（逐字段）**：

```jsonc
{
  "stem_status": { "<subdir>/<file>.f": "<StemState value>", ... },
  "updated": "<log.now_str() 时间戳>"
}
```

- `stem_status`：键是**相对 corpus 根的源路径**（含扩展名），
  实测样例 `"INSTALL/dsecnd_INT_ETIME.f": "PASS"`（`build_lapack/f2c_state.json`）；
  值是 `StemState` 的字符串值。
- `updated`：`save_state` 写入（`state.py:126-128`）。

**写者**：
- `state.save_state`（`state.py:121-128`）；
- 直接调它的是 `EddContext.save()`（`context.py:88-89`）；
- `edd_mods._prune_units_the_corpus_does_not_own`（`edd_mods.py:103`）显式调用；
- `f2c.run`（`f2c.py:115`）在转换后写一次，并在 pipeline 失败时改标 `F2C_FAIL`（`159-167`）。

`save_state` 有一个 **tripwire**（`state.py:124-125`）：
`assert all(v in StemState._value2member_map_ ...)` —— 非 `StemState` 值直接断言失败。

**状态取值**（`StemState`，`state.py:15-26`）：

| 成员 | 值 | 颜色 | 分类 |
|---|---|---|---|
| PASS | `PASS` | green | 终态·成功 |
| WIP | `WIP` | cyan | 进行中 |
| TODO | `TODO` | 无 | 未处理 |
| BUILD | `BUILD_FAIL` | red | 失败 |
| DIFF | `DIFF` | yellow | 运行时失败 |
| TIMEOUT | `TIMEOUT` | yellow | 运行时失败 |
| SLOW | `SLOW` | yellow | 运行时失败 |
| CRASHED | `CRASHED` | magenta | 运行时失败 |
| F2C_FAIL | `F2C_FAIL` | blue | 失败（转换期） |

分类元组（`state.py:44-47`）：
`RUNTIME_FAILS = (DIFF, TIMEOUT, SLOW, CRASHED)`；
`ALL_FAILS = (BUILD, DIFF, TIMEOUT, SLOW, CRASHED, F2C_FAIL)`。
谓词（`29-40`）：`is_pass`、`is_fail`、`is_runtime_fail`、
`is_terminal`（PASS 或任一失败）。

**归一**：`_STATE_ALIAS = {'FAIL': StemState.BUILD}`（`state.py:64`），
`_coerce`（`100-106`）处理它；未知值原样透传（`106`，用于 baseline 之类的虚拟键）。

**虚拟键** `BASELINE_KEY = 'baseline/baseline'`（`state.py:70`），
`load_state` 过滤掉它（`117-118`）。

**读写**：`load_state`（`109-118`）缺失文件返回 `{}`；
`reset_all`（`131-134`）全置 TODO；`reset_retry`（`137-142`）把
`retry_reset_states` 里的状态置 TODO 并返回 TODO 总数。

**输入而非承诺**：`flip.py` 的模块 docstring 与 `reconcile_state`（`flip.py:90-134`）
说明状态表是 flow 的**输入**，不可达的转换会被降级（demote）而非报错——
`reconcile_state` 迭代到不动点，把「自己提供的 module 仍被未转换的 Fortran
unit 使用」的 provider 降回 TODO（`110-132`）。

### 8.2 `latest/` vs `curr/`

路径定义（`context.py:32-33`）：`build_curr = target_dir/'curr'`、
`build_latest = target_dir/'latest'`。

语义（`strategy` 驱动，`context.py:67-69`）：
- `ctx.use_latest = (strategy == 'rotate')`；
- `ctx.incr = strategy in ('overwrite','rotate')`。

同步点：
- `_copy_curr_to_latest(ctx)`（`stem.py:41-45`）：`rmtree(latest)` 后
  `copytree(curr → latest, symlinks=True)`；
- 调用处：`bl_apply` 末尾（`edd_mods.py:372-373`，仅 `use_latest` 时）、
  `stem_apply_pass` 末尾（`555-556`，仅 `use_latest` 时）。

回填点：`stem_reconcile_setup`（`edd_mods.py:508-513`）在
`use_latest and latest 存在 and curr 不存在` 时把 latest 拷回 curr。
`strategy == 'clean'` 则每次 `rmtree(curr)`（`503-507`）。

因此：**`curr/` 是本 cycle 的混合构建树，`latest/` 是最近一次全绿快照；
`rotate` 策略下两者同步，`overwrite` 下 latest 不被更新，`clean` 下 curr 每 cycle 重建。**

### 8.3 `cpp_candidates/` 布局

路径：`target_dir/'cpp_candidates'`（`context.py:31`）。
产物布局（`f2c.py:177-180`、`runner` 侧的 `gen/<t>/`）：

- 转换输出按 subdir 组织：`cpp_candidates/<subdir>/<stem>.cpp|.h`（`f2c.py:179`
  用 `convert_project.organize_pipeline_output(cpp_candidates, stem_to_subdir)` 落位）；
- 哨兵 `_pipeline_done`（`f2c.py:130-135`、`149`）：存在且非 explicit/force 时跳过 pipeline；
- 快照 `_gen_snapshot.json`（`f2c.py:20`）：上次转换的 `.cpp` 哈希表，
  重转后若变化则 WARN（`_check_gen_snapshot`，`34-63`）；
- 运行时头变化标记 `_runtime_rebuild_done`（`reconcile.py:84-86`）。

重转换的唯一入口是 `reconcile.ensure_current`（`reconcile.py:30-45`），
它判断：`cpp_candidates` 缺失/空 → 转（`42-44`）；否则 `_reconcile_stale`
（`55-93`）比较 `src/**/*.py`、`src/runtime/*.h` 最新 mtime 与 `cpp_candidates`
最旧 `.cpp`（或 `_pipeline_done`）mtime。`.py` 更新 → 全量重转
（`_reconvert`，`117-134`）；`.h` 更新 → 只删全部 `.o` 重建（`86-92`），
写 `_runtime_rebuild_done` 防重复触发。

---

## 9. git 守卫

### 9.1 低层

`gitguard.py` 从 `git_utils` 重导出
`git_config_user_name, git_status, git_dirty, git_checkout, git_commit, snapshot_mtimes`
（`gitguard.py:9-12`）。

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `corpus_guard_paths` | `(cfg,repo_root) -> (src_prefix,build_prefix)` | 从 `corpus_root`/`target_dir` 推出两个 repo 相对前缀 | `25-46` |
| `categorize_paths` | `(paths,*,source_prefix,build_prefix) -> dict` | 把路径分成 `src{runtime,non_runtime,all}`/`tests{by_stem,all}`/`corpus`/`other` | `49-82` |
| `git_status_all` | `(root,*,source_prefix,build_prefix) -> dict` | 一次 `git status --porcelain` 的多种视图 | `85-103` |
| `check_critical_clean` | `(root,*,source_prefix,build_prefix) -> list` | 脏的关键路径 | `106-121` |
| `verify` | `(condition,fail_msg,root,rollback_dir='',ok_msg=None) -> bool` | 条件为假则打印并按需回滚 | `124-140` |

`categorize_paths` 规则（`60-82`）：`src/runtime/` → `src.runtime`；
`src/` → `src.non_runtime`；`tests/` → `tests.all`，且按第一段（去扩展名）归入
`tests.by_stem`（`66-70`）；corpus 前缀命中 → `corpus`；否则 `other`。

`CRITICAL_PATHS = ['src/','tests/']`（`gitguard.py:18`）；
`check_critical_clean` 把 corpus 前缀追加进关键集（`116-121`）。

`git_status_all` 顶层键（docstring `88-90`，代码 `92-103`）：
`modified/untracked/deleted/staged/all`，外加 `by_type`（四类各自 categorize 后的结果）。

`verify`（`124-140`）：条件假 → `log.action(..., Action.FAIL)`，
若给 `rollback_dir` 则 `git checkout -- <dir>/` 并返回 False；
真则打 OK（消息为 `ok_msg or fail_msg`）返回 True。

### 9.2 TDD 侧守卫

`git_guard_check(root, entry, head_before) -> list[str]`（`tdd.py:43-65`）三条规则：
1. `git_head(root) != head_before` → `'agent made a git commit — forbidden'`（`55-56`）；
2. **改/删** tests/ 文件 → 报错（**新增 untracked 允许**，`58-61`）；
3. `src/`（modified+untracked）为空 → `'no src/ changes found'`（`62-64`）。

`commit_src(root, entry, author, files_changed=None) -> bool`（`tdd.py:68-99`）：
取 src/ 脏文件；若给了 `files_changed`，**只提交声明过的**，未声明的只 WARN 不提交
（`82-90`）；提交信息 `f"fix: {entry.id} — {entry.fail_type}"`（`92`）。

### 9.3 提交与变体

| 函数 | 消息 | 行号 |
|---|---|---|
| `commit_src`（flow 模块） | 调 `tdd.commit_src` | `tdd_mods.py:450-466` |
| `commit_gap_variant` | `f"gap: {ctx.entry.id} — discriminating variant"` | `tdd_mods.py:470-494` |
| `et_commit` | `gap_commit_message(first_test)` | `error_to_test_mods.py:331-374` |

`gap_commit_message`（`error_to_test_mods.py:41-51`）：从测试名去掉
`test_gap_`/`gap_` 前缀、下划线换空格，形如 `gap: common member order`。

### 9.4 与 AGENTS.md EDD 不变量的对应

| AGENTS.md 不变量 | 代码落点 |
|---|---|
| Loop start：`tests/`/`src/` 无未提交改动则中止 | `edd_git_critical`（`edd_mods.py:108-146`）**但只在 `--fix` 时 ABORT**，否则 WARN |
| error-to-test 后 agent 不得改 src/、NASTRAN 源、`build_nastran/`、既有 tests/ | `et_verify_a`（`error_to_test_mods.py:148-233`）四条 `gverify` |
| 无效测试清理：verify 失败时删 `gap_*` | `gap.cleanup_invalid_tests`（`gap.py:81-97`），调用处 `et_agent`（`error_to_test_mods.py:141-143`）、`et_verify_a`（`230-232`）、`et_collect_tests`（`254-256`）、`et_check_extracted`（`385-387`） |
| gap commit 只提交 `tests/gap_{stem}*` | `et_commit`（`error_to_test_mods.py:334-343`）+ `gap.classify_gap_test_path`（`gap.py:47-78`） |
| tdd 后 `tests/` 不得被改/删；**新增变体允许** | `git_guard_check`（`tdd.py:58-61`） |
| 修复提交只有 `src/` | `commit_src`（`tdd.py:68-99`） |
| 一次提交一层 | `fix:`（`tdd.py:92`）、`gap:`（`error_to_test_mods.py:51`、`tdd_mods.py:485`） |

**一处需注意的偏差**：AGENTS.md 说「Loop start 有未提交改动则 abort」，
但 v2 代码只在 `--fix` 时 ABORT；非 `--fix` 的运行只打 WARN 继续
（`edd_mods.py:121-138`，注释 `111-119` 云云解释了理由：只读的运行不写这些路径）。

---

## 10. 进度与报告

### 10.1 `progress.py` —— 终端进度

`TestProgress`（`progress.py:64-212`）是 runner 的 `on_result` 回调宿主。
构造 `(verbose=True)`。方法：

| 方法 | 职责 | 行号 |
|---|---|---|
| `set_config(cfg)` | 记录当前配置标签 | `96-98` |
| `phase(name,total)` | 关上一阶段、开始新阶段（计数从 0） | `102-123` |
| `phase_done(n=1)` | 当前阶段计数 +n | `125-128` |
| `end_phase()` | 关闭当前阶段 | `130-132` |
| `operating(stem,op)` | 更新进度行的当前 stem+操作 | `134-138` |
| `update(result)` | 折进 stem 表；verbose 时失败打永久行 | `140-154` |
| `finish(results)` | 关最后阶段 + 失败列表 + 汇总表 | `196-212` |

状态排序 `_STATUS_RANK`（`progress.py:51-61`，worst-first）：
`NOT_FOUND:8 > CONVERT_FAIL:7 > CPP_BUILD_FAIL:6 > FORTRAN_BUILD_FAIL:5 >
TIMEOUT:4 > BUILD_FAIL:3 > DIFF:2 > PASS:1 > SKIP:0`。
`FAIL_STATUSES`（`33-35`）是打永久行的集合。

`summary_table`（`253-302`）：三行 `Test`/`Convert`/`Unit`（分组见
`_group`，`262-269`）× 列 `Total/PASS/DIFF/FAIL/Skip`，
`Total` 计 **stem**（唯一测试名的跨配置最差状态，`_stem_status`，`241-250`）。

runner 与它的耦合是**鸭子类型**：`run_config` 通过
`getattr(getattr(on_result,'__self__',None), 'phase_done', None)` 等取方法
（`runner.py:689-698`、`837-838`、`947-948`）。

### 10.2 `webprogress.py` —— 浏览器页的三个 JSON

三个产物，名字是接口（`webprogress.py:39-41`）：

| 常量 | 文件 | 内容 |
|---|---|---|
| `EVENTS_NAME` | `progress_events.jsonl` | append-only 事件流，每行一个 JSON |
| `GRAPH_NAME` | `progress_graph.json` | 静态 MODULE/USE 图 |
| `CKPT_NAME` | `progress_ckpt.json` | flow 自己的 clean/bad/suspect 快照 |

**页本身不在这里写**（注释 `21-26`）：页面是仓库外的静态模板，
读这三个文件。三个文件都落在 `ctx.target_dir`。

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `mode_label` | `(ctx) -> str` | `'all_cpp'` 或 `'target'` | `44-46` |
| `emit_event` | `(ctx,event)` | 追加一行 JSON，盖 `ts` | `50-60` |
| `init_events` | `(ctx,suspect,clean,bad)` | **截断**流并写 `init` 事件 | `63-84` |
| `next_seq` | `(ctx) -> int` | `ctx.webprogress_seq` 单调递增 | `87-96` |
| `batch_event` | `(ctx,stems,outcome,layer,level,parent,**extra)` | 造 `batch` 事件 | `99-125` |
| `write_graph` | `(ctx)` | 写图（layers/producers/edges） | `129-150` |
| `write_ckpt` | `(ctx,clean,suspect,bad,**extra)` | 写计数器快照 | `153-168` |
| `publish_web` | `(ctx,suspect,clean,bad)` | 写图 + 截断流（**不写 ckpt**） | `171-186` |

`init_events` 的载荷（`webprogress.py:77-84`）：
`{'type':'init','total':…,'mode':…,'suspect':[…],'clean':[…],'bad':[…]}`。
`write_graph` 的载荷（`143-149`）：
`{'total','mode','layers','producers','edges'}`。
`write_ckpt` 的载荷（`162-166`）：`{'clean':[…],'suspect':[…],'bad':[…]}`。

EDD 侧调用：`_progress_publish`（`edd_mods.py:391-412`，run 开始时一次）与
`_progress_stem`（`415-432`，每落一个 stem）与 `_progress_ckpt`
（`435-440`）。`_progress_stem` 的 outcome 映射（`427-429`）：
PASS→`clean`；任一 `ALL_FAILS`→`bad`；其它→`pending`。

### 10.3 `report.py` —— agent 报告契约

常量（`report.py:12-15`）：`SCHEMA_VERSION = 1`、
`CONCLUSIONS = ('fixed','not_fixed','need_help')`、`REPORT_DIR = 'tdd_log'`、
`GAP_PREFIX = 'gap_'`。

| 函数 | 签名 | 职责 | 行号 |
|---|---|---|---|
| `report_candidates` | `(root,entry_id) -> list[Path]` | 精确名 + 时间戳前缀变体 + 去 `test_` 变体 | `18-31` |
| `report_path` | `(root,entry_id) -> Path` | 首选精确名，否则**最新**匹配 | `34-48` |
| `remove_report` | `(root,entry_id) -> list[Path]` | 用后即删 | `51-65` |
| `load_report` | `(path) -> (dict\|None, list[str])` | 读 + JSON 解析 | `68-78` |
| `_is_new_variant_test` | `(rel,root) -> bool` | untracked 的 gap 测试（变体） | `81-106` |
| `validate_report` | `(report,entry_id,root=None) -> list[str]` | 契约校验 | `109-185` |
| `validate_report_file` | `(path,entry_id,root=None) -> (dict,list)` | load + validate | `188-195` |

**契约字段（校验依据，`validate_report`）**：

| 字段 | 规则 | 行号 |
|---|---|---|
| `schema_version` | 必须 `== 1` | `120-122` |
| `id` | 等于 `entry_id`，或以 `_<entry_id>` 结尾，或 `test_` 前缀可省 | `123-133` |
| `conclusion` | ∈ `CONCLUSIONS` | `135-137` |
| `files_changed` | 非 need_help 时**非空 list**，且至少一个 `src/` 条目；非 `src/` 条目除非是「新变体 gap 测试」否则报错 | `139-170` |
| `verification` | 非空 list，每项是 dict 且含 `command`，`result` ∈ `('pass','fail')` | `172-181` |
| `root_cause` | 必填（非空） | `183-184` |

`need_help` 时 `files_changed` 允许为空/描述性（`147-157`）。

`report.py` 不产出 HTML/JSON 页面——**它是纯校验模块**。
任务里「report.py 的 HTML/JSON 结构」这一点在代码中不成立：
`report.py` 只读写 `tdd_log/<id>_report.json`；没有 HTML。
HTML/JSON 页面由 `webprogress.py` 产出（第 10.2 节）。

---

## 11. 失败分类

### 11.1 测试级（`runner.RunStatus`）

判定依据在 `run_config`（见 5.3），逐条与「证据」的对应：

| 状态 | 判据（代码） | 行号 |
|---|---|---|
| `NOT_FOUND` | 测试名不在 `discover_tests()` | `544-548` |
| `SKIP` | 在黑名单，或 kind ∈ `PYTEST_KINDS` 而误入 run_config | `551-563` |
| `BUILD_FAIL`（configure） | `cmake` configure `rc != 0` | `632-637` |
| `CONVERT_FAIL` | `ninja f2c_<t>_convert` 后 `gen/<t>/` 无 `.cpp/.h`，且重试一次仍无 | `730-754` |
| `CPP_BUILD_FAIL` | 该 test 有 target 失败且 label 为 `C++` | `1040-1041` |
| `FORTRAN_BUILD_FAIL` | 该 test 有 target 失败且 label 为 `Fortran` | `1042-1043` |
| `BUILD_FAIL`（其它） | ninja 报 `FAILED:`、ctest `***Not Run`/其它 seal/无判词 | `1044-1048`、`1005-1019`、`1056-1068` |
| `DIFF` | ctest seal `***Failed` | `978-988`、`1052-1055` |
| `TIMEOUT` | ctest seal `***Timeout` | `989-991`、`1050-1051` |
| `PASS` | ctest seal ` Passed ` | `1002-1004` |

关键不变式（代码证实）：**无法解释的判词一律失败**（`1063-1068`、
`1075-1082`、`1083-1087`）。

`RunStatus` 是**测试域**状态；`StemState`（`state.py:15-26`）是**stem 生命周期**
状态，两者是不同域（注释 `runner.py:82-86` 与 `state.py:1-5`）。

### 11.2 stem 级（`decision.classify`）

`decision.classify(build_ok, fail_details, bc)`（`decision.py:45-54`）：
- `not build_ok` → `STATE_BUILD`（值 `BUILD_FAIL`）；
- `fail_details` 为空 → `STATE_PASS`；
- 否则 → `_parse_error_tag`（`57-69`）。

`_parse_error_tag`（`57-69`）：
- `fail_details` 含 `TIMEOUT` → `STATE_TIMEOUT`（`59-60`）；
- 取 `fail_details.split(';')[0]` 的首个 token（去尾 `:`）（`61-62`）；
- 以 `CRASHED` 开头 → `STATE_CRASHED`（`63-64`）；
- 以 `FAIL` 开头 → `STATE_DIFF`（`65-66`）；
- token ∈ `(DIFF,TIMEOUT,SLOW)` → 该值（`67-68`）；
- 兜底 `STATE_DIFF`（`69`）。

`fail_details` 的来源是 `reference.extract_fail_details`（`reference.py:215-222`）：
收集以 `CRASHED`/`TIMEOUT`/`SLOW`/`FAIL ` 开头的行，`'; '` 连接；
无匹配行但 `bench_ok` 为假则给 `'DIFF (unknown)'`。

### 11.3 基准计数（`BenchCounts`）

`alcorpora.verify.counts.BenchCounts`（`ALCorpora/alcorpora/verify/counts.py:47-52`）
字段 `p, diff, timeout, crash, total`；`parse`（`55`）从输出解析；
`format(status)`（`102-104`）按状态给 tag。二分流程的 `passed` 判据直接读这些计数
（`bisect_mods.py:570-571`、`924-926`、`857-858`）。

---

## 12. retry / OOM requeue / timeout retry

### 12.1 构建期：victim requeue（OOM 的真实处理）

`_build_with_victim_requeue`（`runner.py:1245-1315`）的精确语义：

1. 整批按请求并行度跑一次（`_cmake(cmd_for(jobs, targets), ...)`，`1295`）；
2. 失败集合 = `FAILED:` 行里提到的 target（`1287-1291`）∪ 产物缺失的 target（`1298-1299`）；
3. `is_victim` 若给则过滤（`1300-1301`）；空集直接返回（`1302-1303`）；
4. 对每个失败 target **以 `-j 1` 单独重跑**（`1305-1314`），
   `rc != 0` 或产物仍缺失才留在返回集。

**它不检测 OOM**（注释 `1258-1273`）。`_cgroup_kill`（`1228-1242`）只在
「`rc==137` 且有预算且 systemd 可用」时为真，**注释明确说它不是构建的失败判词、
没有任何东西基于它重试**（`1236-1240`）。内存墙本身由 `_mem_capped`
（`1175-1190`）施加，预算由 `_mem_budget_bytes`（`1139-1158`）从 MemAvailable 推。

### 12.2 转换期：串行重试一次

转换失败的 target 会被 `ninja -k 0 -j 1` **串行重跑一次**（`runner.py:736-746`），
注释 `733-735` 云云：避免因兄弟任务的资源压力而永久失败。重跑成功者进
`converted`，仍失败者报 `CONVERT_FAIL`。

### 12.3 二分期：纯 TIMEOUT 重试一次

`bisect_batch_classify`（`bisect_mods.py:595-610`）：
`timeout_only = build_ok and crash==0 and diff==0 and timeout>0 and
fail_details and all(line.startswith(('TIMEOUT','SLOW')) for line in
fail_details.split('; '))`；若 `(batch,level)` 未在 `ctx.timeout_retried` 中，
重新入队并记录。注释 `586-594` 云云：纯 timeout 常是环境时序抖动。

### 12.4 EDD 层：fix 尝试与 stem 重试

- `ctx.fix_attempts[key]`（`context.py:76`）在 `stem_mark_wip` 首次进入时清零
  （`edd_mods.py:490`），在 `et_ctx_prepare` 每次 +1（`error_to_test_mods.py:98`）；
  超过 `ctx.tuning.max_fix_attempts` → `fix_outcome='giveup'`（`91-97`）。
- `ctx.stem_retry`（`edd_mods.py:569`）为真时 `stem_exit_check` 返回 `NEXT`
  （`606-607`），外层重跑该 stem。
- `extract_loop` 的重试上限是 `ctx.tuning.max_verify_retries`（`error_to_test_mods.py:491`）。
- `entry_loop` 的重试上限是 `args.max_iterations`（`tdd_mods.py:515`），
  默认 100，只防死循环。

### 12.5 `Tuning` 调节项

`Tuning`（`config.py:32-61`）：`retry_reset_states`、`fix_trigger_states`、
`max_fix_attempts`、`max_verify_retries`。
`Tuning.load()`（`40-61`）从**仓库根** `config.json` 的 `edd` 段读；
缺失/非法则用默认（`35-38` 与 `config.py:27-29` 的 `_DEFAULT` 常量）。

实测当前 `config.json` 的 `edd` 段（来自 `config.json`）：

```json
{"retry_reset_states": ["WIP","BUILD_FAIL","CRASHED","DIFF","SLOW","TIMEOUT"],
 "fix_trigger_states": ["BUILD_FAIL","CRASHED","DIFF","SLOW","TIMEOUT"],
 "max_fix_attempts": 100,
 "max_verify_retries": 3,
 "agent_timeout_min": 120}
```

注意 `max_fix_attempts` 在配置里是 **100**（代码默认是 2，`config.py:37`）；
`agent_timeout_min` 由 `agent._agent_timeout_min`（`agent.py:20-30`）读，默认 120。

### 12.6 agent 超时

`agent.run`（`agent.py:33-56`）在 `timeout is None` 时取
`_agent_timeout_min()*60`（`45-47`），`0`/缺失 → 无超时。
处理在 `agent_runner.run_agent`（不在本仓 EDD 目录内）。

---

## 13. 与 AGENTS.md 不变量的映射（速查）

| 不变量 | 落点 |
|---|---|
| Phase 1 invariant（raw AST 在 8 pass 后销毁） | 与本引擎无关，`runner` 不碰 AST |
| ABI / 名称改写 | `src/abi/`、`flip.object_name_for`（`flip.py:71-78`） |
| 内存布局 | 不在本引擎 |
| 隐式类型 | 不在本引擎 |
| 副作用可见性（SAVE/static 到静态存储） | 不在本引擎 |
| source round-trip | 不在本引擎（CppIR 层） |
| 类型/符号一致性 | 不在本引擎 |
| EDD per-stem clean transaction | 见第 9 章表格 |

---

## 14. 待确认

以下条目在代码中无法完全确定，标注为待确认：

1. **`edd_loop.py --incremental/-i` 的意图**：定义于 `edd_loop.py:67`，
   全 `scripts_v2/edd/` 无读者。是否曾被 `context.py` 读过、是否应删除，
   仅凭当前代码无法判断。
2. **`agent_timeout_min` 的消费点**：`agent.py:45-47` 调用
   `agent_runner.run_agent(..., timeout=...)`，但 `run_agent` 的实现不在本仓
   `scripts_v2/`（来自 `scripts_v2/util/agent_runner.py`，未逐行读）。
   超时的精确行为（SIGTERM/SIGKILL、是否重试）待确认。
3. **`runner._run_configs` 的默认 executor**：`ProcessPoolExecutor`（`runner.py:1622`）；
   测试可注入 `_executor`（`1590`）。生产路径是否总是进程池待确认
   （未找到注入调用点）。
4. **`_mem_budget_bytes` 的实际生效**：依赖 `systemd-run --user --scope` 可用
   （`_systemd_run_available`，`1161-1172`）；在容器/非 systemd 主机上是 no-op
   （`_mem_capped`，`1186-1187`）。当前机器是否生效未验证。
5. **`baseline` 虚拟键 `baseline/baseline`**：`state.py:70` 定义、`load_state` 过滤，
   但本引擎内未找到写入它的生产点（注释云云：由 baseline 失败归属产生，
   代码未证实）。写入者可能在 `find_bad_apples`/其他 flow 或旧版遗留。
6. **`eddy` 之外谁写 `todo_v2.yml`**：本引擎内是
   `verify.sync_todo_v2_from_results`（`verify.py:191`）与
   `verify.sync_todo_v2_incremental`（`verify.py:222`），以及
   `et_commit` 的 `upsert_entry`（`error_to_test_mods.py:362`）。
   `test.py` CLI 的调用点未逐行核对。
7. **`report.py` 的「HTML/JSON 结构」**：任务要求覆盖，但 `report.py` 只做
   JSON 校验，不产出 HTML；HTML/JSON 页产物在 `webprogress.py`（见 10.2）。
   若任务预期的是另一模块，需澄清。
