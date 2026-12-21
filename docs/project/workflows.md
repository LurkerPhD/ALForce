# TDD / EDD / find_bad_apples — 工作流参考

> **作用**: 梳理深 f2c 的三条自动化开发/修复流水线的完整流程。每条流水线都以
> 伪代码 + 流程图形式呈现，并说明其共享的流程引擎。
>
> **代码**: `scripts_v2/alforce_cli.py`, `scripts_v2/tdd_loop.py`,
> `scripts_v2/edd_loop.py`, `scripts_v2/find_bad_apples.py`,
> `scripts_v2/orch/` (Temporal 编排层), 以及 `scripts_v2/edd/` (领域库与业务模块)。
>
> **总览**: [`../architecture/README.md`](../architecture/README.md) · EDD 状态机与 CLI 见
> [`../engine/edd-loop.md`](../engine/edd-loop.md)。

---

## 1. 共享底座：Temporal 编排 + SQLite 领域库 (`orch/` + `edd/store.py`)

三条生产流水线（`tdd_loop.py`、`edd_loop.py`、`find_bad_apples.py`）均为薄客户端，
默认通过 **Temporal**（`scripts_v2/orch/`，运行于 CPython 3.12 `python3`）编排执行；
原有 `edd/modules/` 业务模块由细粒度 unit activity 通过 `CtxShim` 调用，
`edd/mod.py::run_flow` 仅保留作业务模块单测的遗留辅助函数。

### 1.1 状态真源与只读查询

| 存储 | 唯一职责 | 说明 |
|---|---|---|
| git (`src/`, `tests/`) | 源码与测试内容；每次提交带 `ALForce-Unit: <unit_key>` trailer | 启动崩溃对账时用于补写未落库的完成记录 |
| `<repo>/.alforce/state.db` | **全部非 git 领域状态的唯一真源**（SQLite WAL）：`corpus`、`stems`、`todo`、`units`、`events`、`bisect_state` | 事务内同时更新领域状态与 `units` 完成记录 |
| Temporal history (`temporal.db`) | 进程崩溃恢复窗口内的执行位置与重试计数 | workflow 薄、不存领域状态；EDD 每 stem 后 `continue_as_new` |

### 1.2 统一 CLI (`scripts_v2/alforce_cli.py`) 与实时观测

```bash
python3 scripts_v2/alforce_cli.py server up|down|status   # 管理本地 SQLite 持久化 Temporal dev server
python3 scripts_v2/alforce_cli.py worker                  # 启动 ALForce Temporal worker
python3 scripts_v2/alforce_cli.py run <edd|tdd|fix|bisect> -c <cfg> [--wait]
python3 scripts_v2/alforce_cli.py resume <edd|tdd|fix|bisect> -c <cfg> [--wait]
python3 scripts_v2/alforce_cli.py stop                    # 优雅停止：发 request_stop 信号，当前单元跑完后以退出码 76 结束
python3 scripts_v2/alforce_cli.py abort                   # 强制中止：取消当前 activity，清理进程组，存补丁并仅回滚当前单元负责的改动
python3 scripts_v2/alforce_cli.py status [--json]         # 从 state.db 输出一次性快照
python3 scripts_v2/alforce_cli.py watch                   # 只读 Rich Live 实时看板（单元栈、agent 工具流、构建/测试进度）
python3 scripts_v2/alforce_cli.py db init                 # 已备份并移走旧库后，新建空库，记录当前 HEAD 作为对账起点
python3 scripts_v2/alforce_cli.py db check                # 领域库一致性校验
```

`run` 和 `resume` 默认传递 CLI 所属仓库的绝对路径，以便顶层工作流记录进入和退出事件。显式指定的 `--repo-root` 和 `--db` 优先。

后台运行时，另开终端执行 `python3 scripts_v2/alforce_cli.py schedule <workflow_id> <run_id>`。
从启动输出复制两个标识。命令立即采样，此后每 300 秒复查，直到指定运行结束或按 Ctrl-C。
同一运行只允许一个巡检进程。用 `--once` 单次检查。输出同步追加到
`.alforce/patrol/<run_id>.jsonl`。Temporal 状态按运行查询，活动单元、心跳、
提交和 Todo 为当前仓库全局快照，包含子流程。连续无产出提醒需结合大型构建、
全量回归及日志人工核查。巡检不会启停工作流，也不会唤醒聊天会话。

测试发现与失败派发分开记录。新发现但没有实测结果的用例为 `pending`（未验证），
不参与修复派发。失败项为 `open`，通过项为 `done`，公共黑名单项为 `skip`。
部分测试仅更新本轮覆盖的结果。全量回归后仍有 `pending` 时禁止放行，
推进前同时核对 `open=0` 和 `pending=0` 及四配置回归记录。

### 1.3 细粒度单元检查点与崩溃对账

四条 Workflow（`TddWorkflow` 7 单元、`FixWorkflow` 10 单元 + `TddWorkflow` 子流、
`EddWorkflow` 16 单元 + `FixWorkflow` 子流、`BisectWorkflow` 按 batch 拆分）将
agent 调用、构建、基准、单测、全量回归、重转与提交拆分为独立 unit activity：

- **幂等跳过**：每个单元进入前查 `state.db` 的 `units` 表，命中已完成记录直接返回缓存结果，崩溃重启后已完成单元重复执行次数为 0。
- **落盘顺序**：写产物 → `git commit`（带 `ALForce-Unit` trailer）→ `Store.tx()` 同事务写领域状态 + `units` 完成记录。
- **启动对账 (`u_reconcile_crash`)**：清理遗留孤儿 agent 进程组（按 `units.agent_pgid`）→ 仅对孤儿单元保存补丁并按下述范围回滚 → 扫描 `git log` 中带 `ALForce-Unit` trailer 但未入库的提交补写 `units` 记录 → 校验 `cpp_candidates/_pipeline_done` 哨兵。
- **模块信号（业务模块内部约定）**：`NEXT`（继续）、`ABORT`（失败，退出码 1）、`EXIT`（正常提前结束，退出码 0）、`RETRY`（重试当前循环体）、`AGENT_FAILED`（agent 调用失败，退出码 75）、`PAUSED`（响应停止信号，退出码 76）。

取消和崩溃对账只能恢复 agent 启动前干净、已跟踪且属于该单元的文件。
提炼用例和修复测试限于 `tests/`，修复转译器限于 `src/`。保留已有改动与新增文件。
若缺少启动快照、单元归属不明或 HEAD 已变化，只保存补丁。没有孤儿单元时不回滚。

转换阶段派发 Fix 前和提炼未产生用例时复核最新失败及产物。过期目标返回 EDD
重扫，不能凭空生成用例。重转译后也要重新扫描。扫描时仅当产物有效且流水线未报告失败，才将旧失败标记改回 TODO。转换出口依据当前库中的
`F2C_FAIL` 判定，不改写 stem 或重试次数。重试预算在编排入口确定，显式参数优先，
否则读取配置，缺省为 3。显式语料名与构建目录名使用相同的规范化规则。

### 1.4 状态机 (stem 状态)

三条流水线共享同一套 stem 状态(`edd/state.py`),持久化在 `state.db` 的 `stems` 表:

```
PASS  — 该 stem 的 .cpp 已通过构建+基准
WIP   — 正在构建/验证的 stem
TODO  — 尚未处理
BUILD_FAIL — .cpp 编译失败
DIFF   — 基准数值不一致
TIMEOUT / SLOW / CRASHED — 基准运行异常
F2C_FAIL — 转换管线本身失败

成功路径:  TODO → WIP → PASS
失败路径:  TODO → WIP → BUILD_FAIL | DIFF | TIMEOUT | CRASHED
           TODO → F2C_FAIL
```

MODULE/USE 依赖(`edd/dependency.py`): 一个 `module` 生产者只有在它全部的
项目内消费者都达到 PASS 后,才允许被转成 C++(`producer_ready`)。依赖索引
的权威来源是管线产物 `cpp_candidates/.f2c_work/parse.json`。

### 1.4 流程引擎状态 (ctx)

模块之间通过一个共享的上下文 `ctx` 传递状态:

```
FlowCtx (tdd/bisect):  args, root, todo_path, entry, entries,
                       report, head_before, loop_limit
EddContext (edd):       cfg, args, stem_status, build_curr/build_latest,
                       deps/dep_order, fix_attempts, strategy, ...
```

---

## 2. 内循环: TDD 修复 (`tdd_loop.py`)

**作用**: 修复 `src/` 本身。每个 todo 表 中的 open 条目,通过固定的
agent 序列(任务书 → 报告契约 → git 守门 → 回归 → 全量套件闸门 → done →
提交)被修复。**单条目尝试次数无上限** — 条目一直保持 open 直到验证通过,
绝不因尝试次数耗尽而跳过。

**关键文件**: `scripts_v2/tdd_loop.py`, `edd/modules/tdd_mods.py`,
`edd/tdd.py`, `edd/verify.py`, `edd/report.py`, `edd/gitguard.py`。

### 2.1 主流程伪代码

```text
输入: --entry <ID>  (可选, 聚焦单条目)
      --commit <ID> (人工补录提交)
      --reopen <ID> (把 skip 条目重新打开)
      --max-iterations N (默认 100, 仅防死循环, 非单条目上限)
      -j N          (并行构建任务数)

if --commit:
    # 人工补录: 校验报告契约 + 条目须 done, 然后只提交 src/
    return commit_entry()      # 0=成功, 2=契约/状态违规, 1=提交失败
if --reopen:
    mark_reopen(todo 表, ID)
    return

parse 参数
构建 FlowCtx
flow = tdd_flow(args)  或 focus_loop(--entry 模式)
sig = run_flow(ctx, flow)
return 0 若 sig != ABORT 否则 1
```

### 2.2 流程定义 (`tdd_flow`)

```text
todo_parse                                  # 读取并校验 todo 表
loop[entry_loop, cond=has_open_entry, max_iter=args.max_iterations]:
    todo_next_entry                         # 取第一个可分发的 open 条目;
                                            #   不可分发: FORTRAN_BUILD_FAIL /
                                            #   blacklisted / 测试已删除 / requirement
    agent_tdd_task                          # 记录 head_before; 调 agent 修复 src/
                                            #   预检或 agent 调用失败 → AGENT_FAILED，整轮退出
    check_new_tests                         # 本轮新增 tests/ 文件 → 停机，保留文件
    check_report_contract                   # 校验 agent 的 report.json
                                            #   need_help → 自动调 repair-test-case
                                            #   非 fixed → mark_reopen + RETRY
    check_git_guard                         # 守门: 无 git commit / tests/ 未新增或弱化 /
                                            #   src/ 有改动; 本轮新增 tests/ 文件 → 停机
                                            #   (保留文件, 条目不结案); 违规 → 回滚 + RETRY
    branch[verify_kind, selector=entry_kind]:
        unit    → unit_pytest               # pytest tests/unit/<id>.py 须通过
        default → verify_regression         # 该测试全 4 配置(ifort+gfortran × i4+i8)全 PASS
    verify_full_regression                  # 全量套件 × 4 配置, 同步 todo 表
                                            #   (PASS→done, 失败→保持 open)
    commit_src                              # 提交 src/ 修复; 失败仅警告, 不回滚条目
```

### 2.3 流程图

```text
                        ┌──────────────────────────┐
                        │  todo 表 还有 open 条目? │
                        └─────────────┬────────────┘
                                      │ 有
                                      ▼
                     ┌────────────────────────────────┐
                     │ todo_next_entry: 取首个可分发条目 │
                     └────────────────────────────────┘
                                      │
                                      ▼
                     ┌────────────────────────────────┐
                     │ agent_tdd_task: agent 修 src/     │
                     └────────────────────────────────┘
                       │ 预检或 agent 调用失败? ──是──► AGENT_FAILED(退出整轮)
                       │ 本轮新增 tests/ 文件? ──是──► 停机并保留文件
                       ▼
                     ┌────────────────────────────────┐
                     │ check_report_contract            │
                     └────────────────────────────────┘
                       │ need_help? ──是──► 回滚未提交编辑
                       │                  └─► 调 repair-test-case 子 agent
                       │                     └─► RETRY(重新分发真实修复)
                       │ conclusion != fixed? ──是──► mark_reopen + RETRY
                       ▼
                     ┌────────────────────────────────┐
                     │ check_git_guard                 │
                     └────────────────────────────────┘
                       │ 本轮新增 tests/ 文件?
                       │   └─ 是 → 保留文件, 若条目已被增量同步标 done 则重新打开,
                       │            EXIT(本 run 停止, 不进入验证/提交分支)
                       ▼
                       │ 违规?
                       │   ├─ 硬失败(无 src/ 改动/agent 已提交)
                       │   │    ├─ 条目已 done(增量同步所致)→ 正常继续
                       │   │    └─ 否则 回滚 src/ 编辑 + EXIT(本 run 停止,条目留 open)
                       │   └─ 软失败 → 恢复被弱化的 tests/ + mark_reopen + RETRY
                       ▼
                     ┌────────────────────────────────┐
                     │ 分支: 条目类型                   │
                     │   unit    → pytest 该测试        │
                     │   default → 全 4 配置回归         │
                     └────────────────────────────────┘
                       │ 失败? ──是──► mark_reopen + RETRY
                       ▼
                     ┌────────────────────────────────┐
                     │ verify_full_regression: 全量套件  │
                     │   × 4 配置, 同步 todo 表   │
                     └────────────────────────────────┘
                       │
                       ▼
                     ┌────────────────────────────────┐
                     │ commit_src: 提交 src/ 修复        │
                     └────────────────────────────────┘
                       │
                       └───────► 回到循环顶, 重新读 todo 表
```

### 2.4 临时探针与 gap 入库的边界

普通 TDD 只修复**已有条目**,不自动生成或收录变体测试。

- **临时探针**允许存在(用于调查根因、区分多种解释),但只能放在仓库之外的
  临时目录,或修复完成前删除;不得留在 `tests/` 下。修复结束后 `tests/` 中
  不得出现本轮新增的文件。
- **发现真实合法红例**:任何新的红例都必须走普通 gap 的**提炼 → 参考验证 →
  复现 → 入库**路径(`error-to-test` 流程),而不是由 fixer 的临时文件代替验证。
  这样入库的案例同样受"Fortran 参考可构建运行 + 修前 alforce FAIL"的验证约束。
- **守门**:`check_git_guard` 在 `agent_tdd_task` 记录 `tests/` 快照(已跟踪文件
  摘要 + 未跟踪/暂存路径),修复后与本轮快照做差集;本轮新增的任何 `tests/`
  文件(未跟踪或 `git add` 暂存)都会**停止本轮**并**保留文件**供人工处置——
  不删除、不 stash、不进入任何提交。若条目已被 agent 自己的 `test.py` 增量同步
  标为 done,会先重新打开,避免留下无人收录的孤儿变体。修复前就已存在的未跟踪
  文件不属于本轮产物,原样保留、不提交。
- **need_help 独立分支不变**:测试基建缺陷仍由 `repair-test-case` 修复并提交。
- 仓库中已有的变体和全部现有回归**保留不动**。

### 2.5 关键规则

- **唯一结束条件**是 todo 表 没有 open 条目;每次迭代都**重新读取**
  文件(无状态快照)。
- `max_iterations` 只是表不收缩时的防死循环保险丝,**不是**单条目尝试上限。
- **提交独立于 done**: 提交失败/跳过不会把条目回滚到 open(外部 harness
  可能接管提交)。
- **agent 是受限工人**: git 提交与 todo 表 变更一律由脚本执行,agent
  不允许提交(`git_guard_check`)。普通修复只允许改 `src/`;不得修改、删除
  或新增 `tests/` 下任何文件(本轮新增的 `tests/` 文件会停机并保留待人工处置)。
- `--commit` 是人工补录路径: 校验报告契约 + 条目状态 = done 后,只提交 src/。
- 修复提交消息固定: `fix: <entry_id> — <fail_type>`。

### 2.6 Agent 预检失败或正式调用出错 → 停整轮

每次调用先用同一可执行文件、模型参数、环境和工作目录发一条短提示，只要求返回
`OK`，不续接正式任务的会话。预检只有退出码为 0 且回复恰为 `OK` 才放行；
AGY 使用 JSON 回复，其他 profile 检查标准输出的纯文本。这个检查验证的是当前可用性，
不查余额、不推断 `429` 的含义，也不保证剩余额度足够完成任务。它本身会发一次模型请求。

预检失败、正式调用无法启动、超时、非零退出或 AGY 明确报告结构化错误，均走
`AGENT_FAILED` 停机信号。CLI 用专用非零退出码 `AGENT_EXIT_CODE = 75` 传播：
包括内层 TDD→外层 EDD，也包括转换失败修复扫、坏苹果二分和基线全 C++ 扫描。
原始错误通过 agent 日志或 stderr 保留，不重试、不切 profile、不派发下一条，
不执行失败清理或把额度/网络故障记成 case 的 giveup。已落盘的工作和检查点保留。

只有 agent 调用正常结束，后续才进入报告和测试验收。正常调用后的报告不符契约、
修复结论 `not_fixed` 或本地验证失败，仍走原有流程，不与 agent 调用错误混为一类。

---

## 3. 外循环: EDD 增量替换 (`edd_loop.py`)

**作用**: 在真实项目(如 NASTRAN-95)上一次一个 stem 地把 Fortran 替换成 C++,
每步用构建+基准验证。**只修改目标项目的构建产物,绝不修改 `src/`**。

**关键文件**: `scripts_v2/edd_loop.py`, `edd/modules/edd_mods.py`,
`edd/context.py`, `edd/build.py`, `edd/bench.py`, `edd/decision.py`,
`edd/stem.py`, `edd/reconcile.py`。

### 3.1 主流程伪代码

```text
输入: start (位置参数, 四选一: resume|reset|retry|allcpp)
      --config/-c <JSON>  (默认 f2c_nastran95.json)
      --fresh   (wipe 目标目录)
      start=resume  (从保存的 f2c_state.json 继续)
      start=reset   (所有 stem → TODO, 从头转)
      start=retry   (非 PASS stem → TODO 再继续)
      start=allcpp  (假定全 stem 已转, 只做纯 C++ 回归基线)
      -k/--keep-going (失败后继续)
      --fix     (FAIL/DIFF/TIMEOUT 时自动修复单 stem；agent 由 configs/config.json agent_roles 决定)
      -i/--incremental (保留 .o)
      -s/--strategy clean|overwrite|rotate (默认 overwrite)
      -m/--mode debug|release (默认 debug)
      --advance N (处理 N 个 stem; -1=不限)

cfg = load_config(config)
log.install_tee(target_dir/edd_loop.log)
if --fresh:  wipe target_dir
args.resume/reset/retry/all_cpp = (start == ...)   # 位置参数派生布尔
ctx = EddContext(cfg, args)
sig = run_flow(ctx, edd_flow(ctx))
if sig == ABORT: 退出码 1
```

#### 停止、中止与恢复（Temporal Signal + `units` 表）

- **优雅停止**：在另一个终端运行 `python3 scripts_v2/alforce_cli.py stop` 或兼容命令
  `python3 scripts_v2/edd_loop.py stop -c <配置>`。命令向正在运行的 Temporal workflow
  发送 `request_stop` 信号，**不终止任何正在运行的子进程**；当前 unit activity 照常跑完并提交，
  workflow 在下一个单元边界以 `PAUSED` 结束（CLI 退出码 **76**，与正常完成 0、失败 1 及
  agent 调用失败 75 区分）。每个单元 activity 结束后都会检查停止信号（包括 TDD 失败后、
  stem 重试链之间以及 bisect 的每个 batch 之后）。
- **强制中止**：运行 `python3 scripts_v2/alforce_cli.py abort` 发送 `abort` 信号并取消当前
  activity：通过心跳送达取消 → 对 agent 进程组先发 SIGTERM、10 s 后 SIGKILL →
  保存补丁至 `.alforce/salvage/` 并按单元范围回滚 → workflow 以 `ABORTED` 结束。
- **恢复续跑**：运行 `python3 scripts_v2/alforce_cli.py resume edd -c <配置>` 或
  `python3 scripts_v2/edd_loop.py resume -c <配置> [--fix]` 启动新的 workflow run。
  启动先执行 `u_reconcile_crash` 对账，随后按 `state.db` 的 `units` 表跳过已完成的单元
  （已登记的 gap 直接从 `TddWorkflow` 接上，已完成的 TDD 条目与已转换的 `cpp_candidates`
  均不重复执行）。旧的基于文件的 `edd.stop-request` / `edd.paused-repair.json` 机制已从生产
  CLI 移除。

### 3.3 流程定义 (`edd_flow`)

```text
edd_git_critical        # --fix 时关键路径(如 src/)有未提交改动 → ABORT；无 --fix 仅告警
edd_prepare             # 清空日志目录、清理过期的 build_test_v2 构建目录
edd_ensure_candidates   # cpp_candidates 缺失时自动重跑 f2c 转换管线
edd_load_state          # 读 f2c_state.json; --reset/--retry 在此应用;
                        #   构建 MODULE/USE 依赖索引, 发现新 stem 后重建
edd_ensure_origin       # 确保基准(origin)存在, 否则生成之
loop[edd_loop, cond=恒真]:
    branch[main_branch, selector=is_baseline]:
        baseline: bl_setup → bl_build_bench → bl_classify → bl_apply
        stem:     stem_select → stem_mark_wip → stem_reconcile_setup
                  → stem_build_bench → stem_classify
                  → branch[stem_result]:
                        pass → stem_apply_pass
                        fail → stem_apply_fail
                  → stem_exit_check
edd_summary             # 汇总 PASS/FAIL 数量
```

### 3.3 流程图

```text
┌───────────────────────────────────────────────────────────────┐
│  edd_git_critical → edd_prepare                                 │
│  → edd_ensure_candidates → edd_load_state → edd_ensure_origin  │
└───────────────────────────────┬───────────────────────────────┘
                                │
                                ▼
             ┌──────────────────────────────────────────┐
             │  循环[edd_loop]                          │
             │                                          │
             │  分支[main_branch]: baseline 还是 stem?  │
             └───────────────────┬──────────────────────┘
                                 │
                  ┌──────────────┴──────────────┐
                  ▼                             ▼
        ┌─────────────────┐          ┌─────────────────────────────┐
        │ BASELINE:        │          │ STEM:                       │
        │ bl_setup         │          │ stem_select (依赖感知选 stem)│
        │ bl_build_bench   │          │ stem_mark_wip               │
        │ bl_classify      │          │ stem_reconcile_setup        │
        │ bl_apply         │          │ stem_build_bench            │
        └─────────────────┘          │ stem_classify               │
                                     └──────────────┬──────────────┘
                                                    │
                          ┌─────────────────────────┴──────────┐
                          ▼                                     ▼
               ┌──────────────────┐                  ┌──────────────────────┐
               │ PASS →           │                  │ FAIL →                │
               │ stem_apply_pass  │                  │ stem_apply_fail       │
               └──────────────────┘                  └──────────┬───────────┘
                                                                │
                                        ┌───────────────────────┴───────────────────┐
                                        ▼                                           ▼
                              ┌──────────────────────┐                  ┌────────────────────────────┐
                              │ stem_exit_check      │                  │ (--fix 时) 调 fix 子流程      │
                              │  -k / 重试 → 继续     │                  │  error-to-test → tdd →      │
                              │  else → EXIT         │                  │  reconvert (见 §3.5)        │
                              └──────────────────────┘                  └────────────────────────────┘
                                        │
                                        └──────► 回到循环顶
```

### 3.4 单 stem 迭代细节

`decision.select_next_stem` 按依赖顺序选 stem: TODO/WIP 优先,BUILD_FAIL
仅作后备;**F2C_FAIL 永不被循环自动重试**。MODULE 生产者只有在全部消费者
PASS 后才可被选中。

`stem_classify` 判定状态:

```text
if 构建失败:               BUILD_FAIL
else if 有基准失败详情:
    TIMEOUT 在详情中 →     TIMEOUT
    否则按首个失败标记 →   CRASHED | DIFF | TIMEOUT | SLOW
else:                     PASS
```

`stem_apply_fail` 失败落地:
1. 标记 stem 为失败状态,删除其 `.cpp/.h/.o`(回退到 Fortran)。
2. 若 `--fix` 且状态在 `config.json edd.fix_trigger_states` 中:
   调 `fix_flow`(见 §3.5)。
   - `giveup` → stem 保持失败,推进到下一 stem。
   - `retry` → 置 `stem_retry`,外层循环重跑该 stem。
   - `done` → stem 保持 WIP,外层循环重跑。
3. 否则直接推进。

`stem_exit_check`: `-k` 或 fix 重试时继续,否则处理完当前 stem 即停止。

### 3.5 fix 子流程 (error-to-test → tdd → reconvert)

当单 stem 失败且 `--fix` 命中触发状态时,`stem_apply_fail` 调起
`fix_flow`(`edd/modules/error_to_test_mods.py`)。这也是 find_bad_apples
隔离出坏苹果后的修复路径。

```text
et_ctx_prepare        # 失败尝试簿记; 超过 max_fix_attempts → giveup;
                      #   记录 src/ mtime 快照、head_before
loop[extract_loop, cond=not_et_done, max_iter=max_verify_retries]:
    et_agent          # 调 error-to-test agent 生成最小 gap 测试 (tests/ 下)
                      #   预检或 agent 调用失败 → AGENT_FAILED，不清理现场
    et_verify_a       # agent 不得动保护路径(tracked tests/src/NASTRAN/build_nastran)
                      #   违规 → 清理 + RETRY; 顺带撤销 agent 自己的 git 提交
    et_collect_tests  # 只收集未跟踪的 tests/ 新文件, 按格式梯子分类
                      #   (unit / codegen_check / e2e_single / e2e_multi)
    et_verify_structure      # e2e_multi 需 CMakeLists/f2c_convert.txt
    et_verify_fortran_safe   # 硬守门: .f 源码不得含 /* (破坏 gfortran -cpp 预处理)
    et_verify_fails   # gap 测试必须在 alforce 上 FAIL; Fortran 参考必须能构建运行
    et_commit         # 脚本侧提交 gap 测试 + 注册 todo 表 条目(open)
                      #   → et_done = True
et_check_extracted    # 抽取失败: 清理, stem 保持 WIP, RETRY
et_tdd               # 调 tdd_loop.py 清空 todo 表 全部 open 条目
                     #   (§2 的 tdd_flow; 只修 src/, 不收录变体测试)
et_verify_tdd        # tests/ 未被改动 + todo 条目已 done, 否则 RETRY
edd_reconvert        # src/ 在修复期间变化时: 重跑 f2c 转换全部 PASS+WIP stems
stem_keep_wip        # stem 保持 WIP 供下轮再验证; fix_outcome = done
```

**gap 测试格式梯子**(`edd/gap.py`),按"最便宜且能表达"原则:

```text
unit         tests/unit/test_gap_<cause>.py     pytest 必须 FAIL
codegen_check tests/codegen_check/<name>.f        test.py FAIL(无 Fortran 可执行)
e2e_single   tests/e2e_single/<name>.f          test.py FAIL + Fortran 二进制
e2e_multi    tests/e2e_multi/<name>/…           test.py FAIL + Fortran 二进制
                                               + CMakeLists/f2c_convert.txt
```

---

## 4. 坏苹果二分定位 (`find_bad_apples.py`)

**作用**: 大批量转换后,快速找出哪些 stem 的 `.cpp` 破坏构建或基准。
把怀疑集 (suspect) 按 MODULE/USE 依赖分成若干层,每层深度优先二分:
拆成批 → 每批作为临时 PASS 集构建+基准 → 通过的批并入 `clean`,失败的批
继续拆分直到单个 stem 被隔离(`bad`)。

**关键文件**: `scripts_v2/find_bad_apples.py`, `edd/modules/bisect_mods.py`,
`edd/dependency.py`。

### 4.1 主流程伪代码

```text
输入: --config/-c <JSON>
      --batches N (每层批数, 默认 3)
      --target STATE... (要二分的 stem 状态, 默认 PASS)
      --all-cpp (先测全部 stem 为 C++, 失败再二分)
      --resume (从检查点继续)
      --fix (隔离出的坏苹果走 EDD fix 流程)
      -j N, -m debug|release (默认 release；agent 由 configs/config.json agent_roles 决定)

cfg = load_config(config)
log.install_tee(target_dir/find_bad_apples.log)
ctx = EddContext(cfg, args)
sig = run_flow(ctx, bisect_flow(ctx))
退出码 1 若 sig == ABORT
```

### 4.2 流程定义 (`bisect_flow`)

```text
edd_git_critical         # 关键路径必须干净（仅 --fix：该运行会写并提交它们）
bisect_ensure_origin     # 基准 origin 存在
bisect_prepare           # 建 stem 全集 + suspect 集; --resume 从检查点恢复
bisect_all_cpp_probe     # 仅 --all-cpp: 全 C++ 构建一次; 绿→直接退出, 红→继续二分
branch[baseline, selector=resume?]:
    resume → bisect_baseline   # 恢复出的 clean 集须能作为单一构建撑住
    fresh  → (空)
loop[bisect_loop, cond=bisect_has_batch]:
    bisect_layer_start    # 把下一个依赖层提升为批队列; 生产者等待消费者全 clean
    bisect_batch_build    # 构建+基准一个批 (临时 PASS 集 = clean ∪ batch)
    bisect_batch_classify # 批 PASS→clean; FAIL→拆深一层; 单 stem→坏苹果
    bisect_checkpoint     # 写 bisect_ckpt.json (可恢复)
bisect_checkpoint         # 最后一次检查点
bisect_report             # 报告 clean/suspect/bad
bisect_final_probe        # 仅 --all-cpp: 最终全 C++ 探测; 红→ABORT(不许谎报成功)
```

### 4.3 流程图

```text
┌──────────────────────────────────────────────────────────────┐
│ edd_git_critical → bisect_ensure_origin → bisect_prepare      │
│ → bisect_all_cpp_probe (仅 --all-cpp)                        │
└───────────────────────────────┬──────────────────────────────┘
                                │
            ┌───────────────────┴───────────────────┐
            ▼                                       ▼
    ┌─────────────────┐                    ┌─────────────────┐
    │ resume:         │                    │ fresh:          │
    │ bisect_baseline │                    │ (跳过)          │
    └─────────────────┘                    └─────────────────┘
                                │
                                ▼
             ┌────────────────────────────────────────────────┐
             │ 循环[bisect_loop, cond=批队列或层队列非空]        │
             │                                                │
             │  bisect_layer_start                            │
             │     └─ 层内 stem 按行数升序; 生产者延迟到消费者     │
             │        clean; 层拆成 N 批压栈                    │
             │                                                │
             │  bisect_batch_build                            │
             │     └─ 临时 PASS 集 = clean ∪ 当前批, 其余 TODO   │
             │        增量构建(只清理编译模式变化的 .o)+ 基准     │
             │                                                │
             │  bisect_batch_classify  ◄──────────────┐       │
             │     ├─ PASS → 验证确为 C++ 编译 → clean  │       │
             │     ├─ 纯 TIMEOUT → 重试该批一次(排除时序)│       │
             │     ├─ FAIL 且 >1 stem → 拆分压栈继续      │       │
             │     └─ FAIL 且单 stem → 坏苹果            │       │
             │          ├─ --fix 且命中触发状态 → fix 流程│       │
             │          │     ├─ done → 立即重测该 stem │       │
             │          │     ├─ retry → 保持 suspect   │       │
             │          │     └─ giveup → 记入 bad      │       │
             │          └─ 否则 → 回退 Fortran + 记 clean│       │
             │                                          │       │
             │  bisect_checkpoint                        │       │
             └──────────────────┬───────────────────────┘       │
                                │                               │
                                ▼                               │
                     bisect_report                              │
                                │                               │
                     bisect_final_probe (仅 --all-cpp)          │
                                │                               │
                                ▼                               │
                   最终全 C++ 探测失败 → ABORT                  │
                                │                               │
                       (结束, 回到下一批) ◄────────────────────┘
```

### 4.4 关键规则

- **依赖分层**: 层内 stem 彼此没有 producer/consumer 边,可独立二分。
  消费者不 clean 的生产者会被延迟 (deferred),不会过早转 C++。
- **层内排序**: 每层按 Fortran 源行数**升序**排序,优先隔离最便宜的坏苹果。
- **false-clean 守卫** (`_batch_stems_verified`): 批构建只有在其 stem 确实
  以 `.cpp` 编译(overlay 状态 + `.cpp.o` 存在 + `.cpp.o` 不比候选 `.cpp` 旧)
  才算数。overlay 静默失败导致回退到 Fortran 的"假绿"会被视为 ABORT,
  不记录为 clean。
- **纯 TIMEOUT 重试一次**: 环境时序波动可能误杀无辜 stem;同一批先重试一次。
- **检查点恢复**: 每批写 `bisect_ckpt.json`;`--resume` 忽略 `--target`
  (suspect 来自检查点)。恢复后首次构建是全量干净构建。
- **坏苹果处置**: `--fix` 且失败状态命中 `edd.fix_trigger_states` 时,走与
  `edd_loop --fix` 相同的 fix 流程;否则删除其 `.cpp/.h/.o` 回退到 Fortran,
  记为 clean(保持混合树全绿)。
- **最终探测**: `--all-cpp` 二分完毕后,`bisect_final_probe` 把全部 stem
  提升为 PASS 再做一次全 C++ 构建+基准,证明修复后的整体能绿;失败则 ABORT,
  不许谎报成功。
- 进度输出: 目标目录下写出三个 JSON(`progress_graph.json` /
  `progress_events.jsonl` / `progress_ckpt.json`)。本仓库**不**渲染也不 serve
  页面——外部进程读这几个文件自行呈现。

---

### Phase T 测试选择与增量验证

测试引擎从可选的 `tests/suites/impact_policy.json` 读取分支策略；策略中列出的路径必须存在。未提供策略时，运行时头文件变更保守升级到 core。核心集默认从 `HEAD` 采集覆盖，也可显式指定版本、语义矩阵和内建函数清单。

测试库保留全部发现的 stem；`tests/suites/families/` 是按**最高所需里程碑能力族**
划分的非重叠解锁切片（外加正交的 `M10_branch_matrix`），
`tests/suites/core.txt` 由所选基线的全流水线分支覆盖贪心集、
去重语义断言矩阵、标准表面内建覆盖和高风险回归共同构成的快速门禁（排除 `common`
黑名单）。通过 `test.py run --suite <name>` 执行清单时，
每个 stem 都必须仍存在于当前测试发现结果中；缺项或重复项属于配置错误，
不得静默跳过。按需重建清单：

```bash
python3 scripts_v2/build_test_suites.py
python3 scripts_v2/build_test_suites.py --core --jobs 24
```

改动 `src/` 后，`build_impact_index.py` 为洁净基线（默认 `HEAD`）构建紧凑的
规范化 v2 函数体到 stem 倒排索引（排除仅 import 时执行的 `def` 头部行与 docstring）；
`test.py run --affected` 通过 `git diff --base` 与基线 `src/` 摘要校验新鲜度
（工作树正常改码**不会**触发重建），仅按函数体改动选测；`--mode fast` 默认
gfortran/i4（显式 `--fc` / `-i` 优先），`--mode matrix` 跑全配置矩阵。顶层或模块
作用域改动、核心基础设施变更、索引基线过期、未映射的运行时头文件，以及无法安全映射的情况，
均保守升级到 `core.txt`。索引中转换失败或未索引的 stem 也保留在受影响集合中。
首次完整建索引及重建命令为：

```bash
python3 scripts_v2/build_impact_index.py --jobs 24
python3 scripts_v2/test.py run --affected --mode fast
python3 scripts_v2/test.py run --suite core
```

子集执行使用已配置构建树中的单 stem verdict 目标，不改变 CMake 注册图；
因此子集与全量运行共用同一配置指纹。清理构建目录或改变编译配置后，再按
常规 `test.py` 流程执行，不要手工拼接转换、编译和对照循环。

## 5. 三套流水线的关系

```
外循环 EDD (edd_loop.py, 真实项目)
   │  每次 stem FAIL 且命中触发状态
   ▼
fix 子流程 (error_to_test_mods.fix_flow)
   │  ① error-to-test agent 提取最小 gap 测试 → 脚本侧验证+提交
   │  ② 注册 todo 表 open 条目
   ▼
内循环 TDD (tdd_loop.py, 修 src/)
   │  修好 gap 测试对应的 bug, 全量回归, 提交 fix
   │  条目 done
   ▼
edd_reconvert(重新转换) → 外循环重测该 stem
        ▲
        │  (并行/独立可用)
find_bad_apples (find_bad_apples.py)
   │  大批量转换后二分定位坏苹果
   └── 每个坏苹果同样走 fix 子流程(error-to-test → tdd)
```

三条流水线都通过 `edd/mod.py` 引擎、共享 stem 状态机与依赖索引,因此
"换模块 = 换流程" — 改一条线的顺序/行为不动其它线。

---

## 6. 参考命令速查

### 分支感知 e2e 宏矩阵

`tests/e2e_single/<stem>.<ext>` 可配套一个 `<stem>.branch` 文件，声明除默认
宏配置以外的 Fortran/C++ 宏组合，每行格式为 `label|FLAGS`，例如：

```text
wide|-DUSE_WIDE_KIND
legacy|-DAPI_LEVEL=1 -UAPI_LEVEL_2
function|-DSELECT_KIND(x)=x
```

这是 `scripts_v2/test.py run` 的 e2e 验收元数据，不改变常规四配置。转换只
生成一次；矩阵中的每个配置都分别编译/运行 Fortran reference，并用相同宏
编译这份生成 C++，再逐一比较输出。任一 reference 构建/运行异常或 C++ 对照
失败都会使该 stem 失败。标签在一个文件中必须唯一；宏参数只允许独立的
`-DNAME[=VALUE]` 和 `-UNAME` 参数，避免 shell 解释和配置歧义。默认无宏配置
由既有 e2e 路径覆盖，无需重复列出。`-D` 可以定义对象宏，也可以定义
函数宏（例如 `-DSELECT_KIND(x)=x`）；函数宏定义作为一个参数传给 Fortran
和 C++ 编译器，不由 shell 再拆分。

Ninja 构建失败必须按失败 edge 的完整输出路径归属到对应 stem。标准
`e2e_multi` 的矩阵对象文件位于
`cmake/<stem>/CMakeFiles/f2c_<stem>_matrix_<label>_{cpp,ref}.dir/`，而
非矩阵目标通常从 `CMakeFiles/` 开始；两种路径都必须归类为对应的 C++ 或
Fortran 构建失败。若失败未被归属，runner 会将其当作构建目录故障重建，不能
据此声称该 stem 已得到有效 verdict。

该入口只证明文件中声明的宏矩阵，不把有限样本解释为所有预处理器程序的形式
证明。涉及互斥/嵌套分支的语义用例必须列出能选择各臂的有效组合。

| 任务 | 命令 |
|------|------|
| TDD 修复全部 open 条目 | `python3 scripts_v2/tdd_loop.py` |
| TDD 聚焦单条目 | `python3 scripts_v2/tdd_loop.py --entry <ID>` |
| TDD 人工补录提交 | `python3 scripts_v2/tdd_loop.py --commit <ID>` |
| TDD 重新打开条目 | `python3 scripts_v2/tdd_loop.py --reopen <ID>` |
| EDD 增量替换(默认) | `python3 scripts_v2/edd_loop.py resume -c f2c_nastran95.json` |
| EDD 恢复 | `python3 scripts_v2/edd_loop.py resume -c f2c_nastran95.json` |
| EDD 带自动修复 | `python3 scripts_v2/edd_loop.py resume -c f2c_nastran95.json --fix` |
| EDD 全部重置 | `python3 scripts_v2/edd_loop.py reset -c f2c_nastran95.json` |
| 坏苹果二分 | `python3 scripts_v2/find_bad_apples.py -c f2c_nastran95.json` |
| 坏苹果二分+修复 | `python3 scripts_v2/find_bad_apples.py -c f2c_nastran95.json --fix` |
| 坏苹果全 C++ 探测 | `python3 scripts_v2/find_bad_apples.py -c f2c_nastran95.json --all-cpp` |
| 坏苹果恢复 | `python3 scripts_v2/find_bad_apples.py -c f2c_nastran95.json --resume` |
| 全量回归 | `python3 scripts_v2/test.py run` |
