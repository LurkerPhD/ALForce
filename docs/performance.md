# 性能方法论

> 本项目对性能的纪律极严：**一个测得的差值不是原因**（`AGENTS.md` §6）。
> 报告"X 更慢"是**测量**；报告"X 更慢是因为 Y"是**论断**，需要能显示 Y 的最小复现。
> 在最小复现存在之前，唯一允许的输出是**测得的事实 + 下一个实验**。

---

## 1. 滚动基线 `all_pass` 与接受线

**接受线：`current / all_pass <= 1.02`**（2026-09-12 从 `<= 1.0` 放宽，
当时采纳了全局 64 字节函数对齐；见 §3）。

- `all_pass` 是一个**滚动 tag**：**永远指向最新的、通过完整 gate 的 commit**。
  它是唯一的比较锚；比它老的版本已被取代，数字无意义。
- 任何 commit 只要**稳定地**测在线上，就**必须**把 tag 前移
  （`git tag -f all_pass <rev>`）。这是义务，不是选项。
- "稳定" = **同会话交替 A/B，范围不重叠** —— 不是单次读数。
  绝对秒数**跨会话永远不可比**。
- 用之前**确认 tag 指向什么**：`git rev-parse --short all_pass`。
  **一个目录名里含 "all_pass" 的归档不是权威** —— 曾有一个这样的目录比真 tag 老 22 个 commit，
  导致了错误归因（`AGENTS.md`；`docs/reference/lapack-perf-baseline.md:155-159`）。
- **纯 Fortran 构建是负载参考，永远不是接受线**：参考二进制不依赖 `src/`，
  所以它的数稳定，是比率分母的来源。

> **实测注意**：`git tag -l` 里有 `all_pass`；`git rev-parse --short all_pass`
> 解析到当前指向的 commit（本机是 `3f08f8ec`
> `test: give each e2e test its own working directory`）。（数值会随 tag 前移而变，
> 别把某个 commit 当常数。）

---

## 2. A/B 测量要求

来自两份 perf baseline（`docs/reference/mystran-perf-baseline.md`、
`docs/reference/lapack-perf-baseline.md`）：

- **同会话、交替 A/B（ABAB）**，每对**翻转顺序**以抵消 warmup/漂移偏差。
  **绝不**把 A 全跑完再跑 B。
- **有方向性的结论**要求 ≥5 轮（MYSTRAN baseline 要求 ≥9），
  且两组**范围不重叠**（lapack 的例子 `122.40 < 124.67`）。
- 比较**比率**，不是绝对秒数。
- 噪声事实：同会话前 ~5 轮偏慢后进入平台；同一二进制**跨会话**中位数差 1.03%；
  18 轮范围 1.66%。**低于 ~2% 的差异单次测量分辨不出。**
- **同一二进制**的前段与后段（同会话）也**不可比**（~1%）——
  这正是为什么必须**交错**而不是先后。

`scripts_v2/test_perf.py` 的 `run_abab`（`:97-130`）就是这条的形状：
交替 fort/cpp `pairs` 次，可选 `taskset -c N` 绑核，取各自最小墙钟与最小 cycle。

---

## 3. `-falign-functions=64` 是**固定构建策略**

**不是可选项**，不许删、不许条件化、**绝不**缩小到具名文件/库/target。
生成的 C++ 与 Fortran **两边都加**（语料 config 的 `policy_flags`；
`scripts_v2/edd/generic_builder.py:57-61` 的 `DEFAULT_MODE_FLAGS` 是默认）。

**为什么**：一个热函数的速度取决于它的代码落在哪个 64 字节相位。
**同样的机器码、同样的数据，只有链接地址变了 → instructions 相同、
cycles +31.5%、`stalled-cycles-frontend` 17.7×。**
最小复现在 `tests/perf/repro_code_alignment/`：

- `code_address.f` —— 2026-09-11 追一个 +16% MYSTRAN 回归时找到的；
  netlib `dgemv` **字节相同**的机器码落在不同地址（mod 64 = 0 vs 16），
  instructions 平（+1.2%）而 cycles +21%、frontend stall 17×。
  四个 64 字节相位里恰有**一个**慢 ~35%，并在该相位 +64 处复现。
- `run.sh` 在 pad `0 16 32 48 64 80 96 112` 构建 `dhry.o`，
  只移动 `dhry_` 的链接地址（`main` 不动，作为对照），
  `--fixed` 加 `-falign-functions=64`（效应消失），`--perf` 加 perf stat。

**为什么两边都加**：参考侧也是相位受害者（其 `dgemv_` 曾落在 mod 64 = 32）。
只对齐一边会让打印出的 `curr/origin` 比率**靠另一半运气差而虚高**。

**已知、接受的残差**：全局对齐**消除**布局回归，但**不**超过旧锚。
实测（只对齐 C++ 侧）1.142 → 1.017；对齐全部会把别的函数推到坏相位，
所以纯 C++ 侧的数仍高估了修复。**参考侧自己也快了 ~12.6%**，
对齐后 vs 对齐的比率是 **≈1.18**，不是 1.017。这个残差就是线定在 1.02 的原因。

**为什么通用而不是按名**：转译器**无法知道**目标项目里哪些文件是性能关键的；
特判它们是被禁止的（一个 BLAS-target-scoped 的变体曾被实现、测量、然后**移除**）。

---

## 4. 报告一个性能结论，需要什么

| 需要 | 为什么 |
|---|---|
| 隔离的微基准，**同方向、同量级**复现效应 | 证明机制 |
| 全语料 A/B | 证明修复动了**真数字** |
| 交替同会话、范围不重叠 | 分离效应与会话漂移 |
| **算法核算**：N × 每次成本 ≈ 观测差 | 计数对不上量级 → 故事是错的，不是测量 |

### 运行效率问题的 `gap` → `fix` 流程（`tests/perf/`）

解决运行效率问题必须与正确性缺陷一样严格遵守两步独立提交的 `gap:` → `fix:` 工作流，
区别在于最小复现必须是 **`tests/perf/perf_<name>.f`** 微基准案例（而非普通 e2e 用例）：

1. **先定位并提交微基准复现**：在修改任何 `src/` 文件之前，把热点抽象成独立的 Fortran 微基准放入
   `tests/perf/perf_<name>.f`（如涉及并发或契约，可附带 `tests/runtime/` 探针），用
   `python3 scripts_v2/test_perf.py` 实测复现同方向、同量级的 `wall|cyc` 差距，然后**单独提交**：
   `gap: perf_<name> — <reason>`（仅含 `tests/` 文件，记录基线比值）。
2. **再修改 `src/` 并完成三重验证**：改动 `src/` 后，依次验证：
   - 微基准复跑（`python3 scripts_v2/test_perf.py`）确认目标差距消除；
   - 全量 4 配置回归（`python3 scripts_v2/test.py run`）`0 FAIL, 0 DIFF`；
   - 全语料同会话交替 ABAB（`python3 scripts_v2/corpus_perf.py`）确认真实指标显著下降。
3. **独立提交修复**：`fix: perf_<name> — <reason>`（仅含 `src/` 文件），严禁与 `tests/` 混在同一个提交中。

**反例纪律**（`AGENTS.md` §6）：

- **"看起来像原因"的代码不是原因** —— 能指出 diff 只是调查的**开始**。
- **计数解释不了量级就不是原因** —— "多了 N 个 guard" 不能解释 17% 回归，
  除非 N × 每次成本 ≈ 17%。**先做算术。**
- **被推翻的假设不是发现**。本手册记录的几个"已推翻"要照抄：
  "把 `construct` 变成真空就能删掉循环" —— **假**；
  "大部分 delta 是 `_M_default_append`，换个容器就能收回" —— **也假**
  （`f2c::array` 就是 `arr`，section 算术那 ~40% 与容器无关）。

---

## 5. 归档与重放：`archive_state.py` / `rebuild_from_archive.py`

**一个测得的数离开产生它的状态就无法解释**，而 build 目录会被下一次运行清掉。
所以 `scripts_v2/archive_state.py` 把一次运行**全部**捕获进
`benchmarks/history/<stamp>_<rev>[_label]/`：

| 捕获 | 为什么需要 |
|---|---|
| 二进制（`<id>_curr`、`<id>_origin`） | 实际被测量的东西 |
| `<id>_cpp_candidates.tar.zst` | 生成的 C++ —— 你在版本间 diff 的东西 |
| `<id>_f2c_state.json` | 当时哪些 stem 是 C++（全 C++ 基线 1964 PASS） |
| `src.tar.zst` | 编译器的 `src/`，含生成码 `#include` 的 `runtime/` 头 |
| flags（从 build 的 `CMakeCache.txt`） | 它是怎么被编译的 |
| `uncommitted.diff` + `untracked.txt` | **脏**树的版本 —— 它根本没有 commit id |
| `META` | revision/branch/dirty/label/各 artifact 的 sha256/时间/比率/gate 判词 |

`cpp_candidates` + `src` 合起来**足以**做一次全 C++ 构建：
`scripts_v2/rebuild_from_archive.py` 能在 scratch 树里重建。

### 命令

```bash
python3 scripts_v2/archive_state.py                  # gate 之后跑(门禁会自己调)
python3 scripts_v2/archive_state.py --list           # 计时索引
python3 scripts_v2/archive_state.py --list-sources   # 每个归档装了什么
python3 scripts_v2/archive_state.py --prune-behind all_pass   # 删被 tag 取代的
```

### 构建一个"不是当前树"的版本 —— 唯一允许的方式

**有 `rebuild_from_archive.py` 之后，写任何手搓构建脚本都是禁止的。**
三个任务，一个工具：

```bash
# 1. 检查某版本的源码
python3 scripts_v2/rebuild_from_archive.py --list
python3 scripts_v2/rebuild_from_archive.py --rev <rev> --cat EMG4/MITC4.cpp
python3 scripts_v2/rebuild_from_archive.py --diff <revA> <revB> [--full]

# 2. 快速、按内容一致地重现某版本
python3 scripts_v2/rebuild_from_archive.py --rev <rev> [--verify]

# 3. 对生成的 C++ 做一次临时手改,再构建
python3 scripts_v2/rebuild_from_archive.py --rev <rev> --extract-only
$EDITOR /tmp/f2c_rebuild/cc/mystran/<subdir>/<STEM>.cpp
python3 scripts_v2/rebuild_from_archive.py --rev <rev> --build-only
```

任务 3 是**一切手搓构建的官方替代**：scratch 树持久、`--build-only` 复用它所以编辑存活、
与归档的 diff 写到 `<scratch>/manual.diff`（无 commit id 的版本因此可恢复）。
`--reset` 丢弃编辑。

### 三条被工具强制的规则（每条都来自一次静默失败）

1. **由内容、不是 revision 决定身份**。每个归档由一个**生成树**与一个 **`src/`** 的
   digest 寻址。revision 不够：**脏树根本没有 revision**。物化时会重新解包并**重校 digest**，
   一个不忠实的拷贝会 loud fail。
2. **构建绝不能静默用主树的 runtime**。构建从**自己所在位置**推 runtime include 路径，
   所以 `scripts_v2/edd/generic_builder.py --project-root <dir>` 存在就是为了重指它。
   没有它，checkout 之外的构建会编译到**本 checkout 的 `src/`**，结果**不是**归档的二进制。
3. **`--cpp-candidates` 只有与 `--f2c-state` 同用才生效**。单独给会让 `main()`
   走纯 Fortran 路径，**无声**产出一个看似合理的纯 Fortran 二进制。
   同理生成树必须是**子目录布局**（不是平的），否则每个 stem 记 "*.cpp not found"
   并静默回退到 Fortran。**验证方式是大小**（~21MB C++ vs ~6MB Fortran）与
   `nm -C | grep -c 'f2c::'`，**绝不是**"它构建了"。

**诚实性 sanity check**：重建一个归档 revision 应**复现**归档的二进制 ——
`edd_loop` 报 `build hash: <sha>`，与 `benchmarks/history/index.tsv` 里的
`<corpus>_sha` 一致。

### `index.tsv`

每 checkout 生成，每个语料一块列。共同前导列：
`dir, rev, branch, state, label`；每语料 `<id>_sha, <id>_origin_s, <id>_curr_s,
<id>_ratio`；尾部 `src_sha, gate, srcs`。两侧都记，因为 origin 时间会随机器负载漂移。

> **注意位置**：`archive_state.py:75-77` 硬编码写 `benchmarks/history/`，
> 但本 checkout 里 `benchmarks/` **不存在**（gitignore `benchmarks/`），
> 现存历史在 **`benchmarks.bak/history/`**（`*.bak` 被 gitignore）。
> 引用 `benchmarks/history/index.tsv` 路径时要说明本 checkout 的实际位置。

---

## 6. 确定性

`scripts_v2/util/check_determinism.py`：验证 alforce 在不同 `PYTHONHASHSEED`
（`(0,1,2)`）下产出**逐字节相同**。比较输出目录**逐文件**；
report JSON 里的 `timestamp` 字段会被归一掉，避免**假**非确定性违规。
退出码 0 确定 / 1 有差异 / 2 管线错误。
它守的是归档/EDD 的 DIFF 正确性 —— 非确定发射会破坏增量构建与归档 diff。

---

## 7. 性能工作里**不要**重复的已知死路

（摘自 `AGENTS.md` 的 MYSTRAN 记录，每一条都烧掉了一次 rebuild。）

1. "把 `construct` 变成真空、编译器就会删循环" —— 不成立；
   语料上 instructions 比率**一模一样**（1.0330），反汇编也无差。
2. "给 `arr` 拷贝构造加 memcpy 快路径" —— 实现了并**保留**（墙钟约 +0.005），
   但 instructions **没动**（1.0322 → 1.0330，噪声内）。
3. **"大部分 delta 是 `_M_default_append`，换容器能收回"** —— 错得最要紧。
   `f2c::array<T,N>` **就是** `arr<T,N>`（`array_dispatch.h` 里 `static_assert` 钉死）；
   该 term 归零也只降到 ~1.025，**仍在 1.02 线外**，因为 section 算术那 ~40%
   与容器无关 —— 那需要表达式模板，是**新的一层**。

**当前的余量在哪**：MYSTRAN 的额外开销在 **MITC4 族**（`docs/reference/mystran-perf-baseline.md`
与 memory 系列）。整矩阵表达式是下一个杠杆（`mitc4-whole-matrix-expression-is-the-next-lever`）。

---

## 8. 语料性能的标准测法与自动归档：`scripts_v2/corpus_perf.py`

一个总耗时比值不是性能测量：它把一个慢 30 倍的用例藏在五十个持平的用例后面，
不涉及内存，而且当 Fortran 一侧只是复用了旧会话的数据时，它甚至不是"同一个量"的比值。
实测过的三种失真（均来自 `bench_runs`）：

| 现象 | 原因 |
|---|---|
| MYSTRAN 比值 138.8x | Fortran 基线行只记了"准备 origin"的墙钟 0.04s，把 CPU 总时间除了上去 |
| dftd4 比值 0.021x | Fortran 8 个用例、C++ 9 个用例，用例集不同却直接相除 |
| bspline 比值 0.83x | C++ 只跑了 3/9 且中止，仍然算了比值 |

`corpus_perf.py` 对同一语料的 **同一套 suite**，在 **同一会话** 里 **交替**（F→C、C→F、…，先丢弃
`--warmup` 对）运行 `origin_<mode>` 与 `curr` 两个构建，不转换、不构建，只测量，并**自动归档到
`.alforce/state.db` 的 `perf_profiles` 表**与 `benchmarks/perf_profiles/` 目录。

### 8.1 两档确定性 Profile（采样绝不混入测时）

| 档位 | 包含阶段 | 适用场景 |
|---|---|---|
| `--profile simple`（默认） | **转译阶段**：独立临时目录全量 `run_pipeline.py`（`F2C_TIME_PASSES=0`），采集耗时 / CPU 占用率 / LOC/s / 步骤拆分 / Peak RSS / 整棵进程树 Peak PSS / LOC 膨胀比 / HIR 规模；**运行 Phase 1**：无扰动交替测时 + `wall/user/sys`/CPU 占用率 + `getrusage` 资源 + 环境卫生检查 + 产物指纹 + DB/产物归档 | 日常回归与 `regression_test.sh` 默认自动采集 |
| `--profile detailed` | 上述全部 + 转译启用 `F2C_TIME_PASSES=1`（逐 Pass 耗时与 RSS/Peak 内存）+ 独立 **Phase 2**（3 组共 14 项 `perf stat` 硬件计数器，分组采集避免复用缩放）+ 独立 **Phase 3**（`perf record` Top-25 热点函数与 `.folded` 折叠调用栈） | 追查转译或运行性能回归、定位具体慢 Pass / 热点函数与微架构瓶颈 |

> Phase 2 和 Phase 3 均为独立运行，绝不计入 Phase 1 的耗时比值。

### 8.2 有效性（不满足则不给比值，`valid: false`，仍归档原因）

| 条件 | 检查 |
|---|---|
| 构建等价 | 两侧 `-O` 级别相同（取最后一个 `-O*`），且两侧都带 `-falign-functions=64`（见 §3）；否则拒绝，除非 `--allow-flag-mismatch` |
| 全部通过 | 每一次运行 `ok` 且 `failed == 0` |
| 用例集一致 | 两侧所有运行执行的用例名集合完全相同 |
| 同量比较 | 比值只用 suite 自报的 CPU 秒（`Benchmark Total CPU time`，`RUSAGE_CHILDREN` 增量），不使用墙钟 |

执行环境：`OMP_NUM_THREADS` / `OPENBLAS_NUM_THREADS` / `MKL_NUM_THREADS` 默认 1；`--cpu-pin` 经 `taskset`
绑核；并行度由语料 plan 自己决定。

### 8.3 采集维度

| 视图 | 指标 | 回答什么 |
|---|---|---|
| A. 时间 | 总 CPU 比；各侧 min/median/max 与 RSD；范围是否重叠、是否在 2% 噪声内；逐用例 geomean / P50 / P90 / max；最慢 3 个用例 | 整体慢多少、慢在哪、是否可信 |
| B. OS 资源 | `wall` / `user` / `sys`、CPU 占用率 `(user+sys)/wall`、`sys` 占比、`minflt/majflt`、`nvcsw/nivcsw`、最重单进程峰值 RSS 及比值 | 是计算受限还是 I/O/分配/swap 抖动；是否受抢核污染 |
| C. 硬件计数器（`detailed` / `--perf-stat`） | 3 组 14 项：`instructions`、`cycles`、`IPC`、`branches`/`branch-misses`（失误率）、`cache-references`/`cache-misses`（LLC）、`L1-dcache-loads`/`misses`、`dTLB-load-misses`、`stalled-cycles-frontend`、`task-clock`、`context-switches`、`cpu-migrations`、`page-faults` | 慢是"指令多"还是分支/缓存/TLB/前端停顿 |
| D. 热点（`detailed`） | 两侧独立 `perf record -F 499 -e cycles:u --call-graph dwarf,8192` → `profile_{fortran,cpp}_top.txt`（Top 热点）与 `profile_{fortran,cpp}.folded`（火焰图折叠栈） | 具体哪个函数贡献了额外耗时 |
| E. 环境与产物指纹 | git commit/branch/dirty、CPU 型号、governor、loadavg、空闲内存/swap、编译 flags hash、二进制体积/SHA-256、Fortran/C++ LOC | 跨天可追溯、自动生成 `hygiene_warnings` |
| F. 转译效率（`--skip-convert` 可跳过） | 临时目录隔离跑全量 `run_pipeline.py`：墙钟 / user / sys（`sys` 占比）、有效核数与并行效率（`effective_cores / cpu_count`）、并发进程数（peak / avg）、LOC/s 与 files/s、逐步骤 `step_stats`（wall / CPU / 有效核数 / 并发数 / 峰值 PSS）、Peak RSS 与整棵进程树 PSS（peak / avg / MiB/kLOC）、树 Peak RSS、`minflt/majflt/nvcsw/nivcsw`、LOC 膨胀比、HIR entities/nodes/storage；`detailed` 额外记录 `F2C_TIME_PASSES=1` 逐 Pass 耗时与内存（`convert_passes.tsv`）及采样时间线（`convert_timeline.tsv`） | 全面监控前端/中端/后端的转译速度、内存与多核并行度，拦截退化与 OOM（如 `031-pfunit`） |

逐用例比值只统计 Fortran 侧不短于 `--min-case-ms`（默认 50 ms）的用例；更短的用例由进程启动与 I/O 主导，
单独计数（`n_short_cases`），不进入 geomean / 分位数。

### 8.4 自动归档与门禁集成

- **数据库**：每次运行（无论 `valid` 真假）自动写入 `.alforce/state.db` 的 `perf_profiles` 表；无效运行保留 `invalid_reason`，所有比值列为 `NULL`。用 `--no-db` 可跳过落库（仅供调试）。
- **产物包**：默认写入 `benchmarks/perf_profiles/<YYYYMMDD-HHMMSS>_<corpus>_<tier>_<git_rev>/`，包含 `summary.json`、`report.md`、`cases.tsv`（有效时），`detailed` 另含 `profile_{fortran,cpp}_top.txt` 与 `profile_{fortran,cpp}.folded`。
- **历史查询**：`python3 scripts_v2/corpus_perf.py --history [--corpus <name>] [--profile simple|detailed] [--limit N]`。
- **全门禁集成**：`regression_test.sh` 在每个语料 `allcpp` 通过后自动以 status-only 方式运行 `corpus_perf.py`，通过 `PERF_PROFILE=simple|detailed|off`、`PERF_PAIRS`、`PERF_WARMUP` 控制（默认 `simple`、2 对、1 对 warmup）。

### 8.5 与接受线的关系

- 版本回归：仍按 §1 对 `all_pass` 做同会话 ABAB（`current / all_pass <= 1.02`）。
- 对原生 Fortran：本节的多维指标，长期追踪离原生还有多远。

### 8.6 `bench_runs` 的比值规则

`bench_runs.ratio` 只在**同一个量**上计算：两侧用例集相同时用逐用例总和；否则两侧都有 suite 自报 CPU 时用 CPU；
**从不使用墙钟**，失败的运行不记比值。`ensure_origin` 发现 origin 已存在而直接复用时，不再写入 Fortran 基线行。

```bash
python3 scripts_v2/corpus_perf.py -c configs/f2c_mystran.json                      # simple（默认，自动入库）
python3 scripts_v2/corpus_perf.py -c configs/f2c_mystran.json --profile detailed   # detailed（+ 计数器 + 热点，自动入库）
python3 scripts_v2/corpus_perf.py --history --corpus mystran --limit 10            # 查询历史归档
PERF_PROFILE=detailed ./regression_test.sh                                         # 门禁后自动跑 detailed 并入库
```
