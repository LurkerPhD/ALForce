# PDD 层 — 语料入库与验收（admission）

> PDD = **Project-Driven Development**。本层把**一个真实工程**变成 ALForce 能消费的两个
> 协议：一个**构建协议**（`protocol.json`，回答「它怎么被构建」）和一个**验收协议**
> （`verification_plan.json`，回答「怎么判定它跑对了」）。入口是 `ALCorpora/admit.py`
> （流程驱动器）与 `ALCorpora/bench.py`（固定工具入口）。
>
> 本文只覆盖**语料入库与验收**这一条链：目录约定、CLI、schema、skill、暂存目录。
> 读者的前提是「完全不了解本项目」。
>
> **调研纪律**：本文结论只依据代码。docstring/注释/README 可能过期——它们只用来定位，
> 不作事实依据；仅靠注释支撑的结论会标注「注释云云，代码未证实」。每条论断带
> `相对路径:行号`。
>
> **关联文档**：本目录索引见 [`README.md`](README.md)（其中列有 `overview.md`，
> 讲 `alcorpora/` 核心包；写作本文时该文件由并行任务负责，尚未落盘，故本文不假设其
> 内容）。`docs/` / `docs/pdd/` 下其余既有文档有 `docs/edd.md`、
> `docs/protocol.md`、`docs/architecture/`。

---

## 0. 文件地图（本层）

```
ALCorpora/
  admit.py                      流程 DRIVER：编号→拉取→原生→§A→§B→登记行
  bench.py                      固定工具入口：每个 subcommand 一个原子操作，全部委托
  benchmark/
    benchmark.csv               语料台账（唯一被 git 跟踪的 benchmark/ 文件）
    <NNN>-<name>/               一个语料 = 一个目录（001-005 tracked SOURCE；006+ 不跟踪）
  skills/
    fetch-benchmark-project/    拉一个工程进 benchmark/：SKILL.md + scripts/fetch.py（机械半）
    onboard-project/            把工程变成两协议：SKILL.md + scripts/onboard.py
                                 + reference/{protocol,verification-plan}-template.json
  alcorpora/
    private_protocol.py         构建协议 schema（Protocol）+ problems()
    verification_plan.py        验收协议 schema（VerificationPlan）+ problems()
    onboard/extract.py          从构建树读出协议；capture_verification（读声明）
    onboard/make_extract.py     make 后端（make -Bn）
    onboard/selfcheck.py        §A：从协议重建并比对
    verify/cli.py               §B：跑一个 verification_plan.json
    verify/suite.py / reference.py / compare.py   运行与判定
    volatiles.py                度量两次参考运行「动了但未声明」的行形状
    output_layout.py            输出目录规则、RESULTS_DIR、RUN_OUTPUT_DIRS
    seams.py / agent.py         接缝的 typed contract 与 agent 调用
  .corpus-<NNN>/                012/013 的语料专属参数暂存（gitignored）
  readmit_012_013.sh            重证 012/013 的脚本样例
```

---

## 1. benchmark 目录约定

### 1.1 目录命名

`benchmark/<NNN>-<name>/`，`NNN` 是**三位零填充的入库号**，`name` 是工程名
（`admit.py:735`；`admit.py:732-733` 由 `--name` 或 `source` basename 派生，并剥掉
结尾 `.git`）。

入库号 = **入库顺序**（不是密度）：`next_number()` 取**最小未占用号**
（`fetch.py:85-101`：`while n in used: n += 1`）。因此一次失败的入库不留下空洞，下一个
工程复用该号。

### 1.2 哪些被 git 跟踪

`.gitignore:7-24` 把 `benchmark/*` 整体忽略，再白名单：

| 路径 | 是否跟踪 | 说明 |
|---|---|---|
| `benchmark/benchmark.csv` | ✅ | 台账 |
| `benchmark/001-minFortran/` … `005-goldenField/` | ✅（**SOURCE only**） | 五个最小样例：`CMakeLists.txt`、`src/`、`verification/`、`facts.json` |
| `benchmark/*/protocol.json` | ❌ | 生成物（协议） |
| `benchmark/*/verification_plan.json` | ❌ | 生成物（验收计划） |
| `benchmark/*/origin_release/` | ❌ | 生成物（golden 来源） |
| `benchmark/*/benchmark_results/` | ❌ | 生成物（一次运行的输出） |
| `benchmark/*/.work/` | ❌ | 生成物（§A/§B 的 scratch） |
| `benchmark/006+`（真实工程整树） | ❌ | 整份第三方 checkout |

`.gitignore:18` 的注释把 `protocol.json` / `verification_plan.json` 定性为 OUTPUT——
注释云云；代码侧的同一事实见 `admit.py:497`（`origin` 写进 dest）、`fetch.py:477`
（`proto.save(dest / 'protocol.json')`）。

### 1.3 一个语料目录里有什么（逐文件）

以 `012-NASTRAN-95` 的实测布局（`find benchmark/012-NASTRAN-95 -maxdepth 2`）为准：

| 条目 | 谁写 | 职责 |
|---|---|---|
| `<ProjectName>/` | `fetch()`（`fetch.py:172-211`） | 工程自身的 checkout（内层源码树；见 §2.4 `_inner_source`） |
| `protocol.json` | `prove_legal`（`fetch.py:477`） | **构建协议**（`Protocol`，§3.5） |
| `verification_plan.json` | `prove_legal`（`fetch.py:495`、`fetch.py:531`） | **验收协议**（`VerificationPlan`，§3.6） |
| `origin_release/` | `suite.ensure_reference`（`fetch.py:511-513`） | 参考运行的 golden，`golden.root == '{origin}'`（`012` plan） |
| `benchmark_results/` | `verify.cli` 运行期 | 一次运行的输出根（`output_layout.py:56` `RESULTS_DIR='benchmark_results'`） |
| `.work/` | `prove_legal`（`fetch.py:461`） | §A/§B 的 scratch；内含 `tree/` 镜像（`fetch.py:551-554`）；`RUN_OUTPUT_DIRS` 一员 |
| `facts.json` | 人工/skill（样例内为 tracked SOURCE） | 工程声明「程序要跑起来需要什么」等树无法自证的事实（§3.3） |
| `verification/` | 工程自带（tracked SOURCE） | 验收输入：每 case 一个目录（`012` 的 `cases.kind='one_per_dir'`） |

**五个最小样例**（`find benchmark/00*`）：

- `001-minFortran/`：`CMakeLists.txt` + `source/{main,m_mod,user}.f90`（纯 Fortran）。
- `002-minCpp/`：`CMakeLists.txt` + `src/{main,util}.cpp` + `util.h`。
- `003-goldenDemo/`：`CMakeLists.txt` + `src/main.cpp` + `verification/{one,two}/*.in`。
- `004-goldenChain/`：`003` 形状 + `facts.json`（`chains`）+ `verification/c{1,2,3}/c*.in`。
- `005-goldenField/`：`003` 形状 + `facts.json`（`field_model`）+ `verification/q{1,2}/q*.in`。

**关于 004/005 的 `protocol.json` + `verification_plan.json`**：任务书提到它们是「小型完整
样例」，但**本 checkout 磁盘上不存在**（`ls benchmark/004-goldenChain` 只有
`CMakeLists.txt / facts.json / src / verification`）。它们是 §1.2 的 gitignore 生成物，
由 `bench.py admit <dir>` 重证时生成；本 checkout 未跑重证。因此本文的**完整协议样例以
012 的磁盘文件为准**（真实、已在盘上）。004/005 目前只提供 `facts.json` 形状
（§3.3）。`待确认`：004/005 是否在 CI 中重证。

---

## 2. `admit.py` — CLI 与入库流程

`admit.py` 是**流程 DRIVER**：解析参数、按序驱动步骤、写台账行。机械半
（编号/拉取/原生工具链/§A/§B/登记）在 `skills/fetch-benchmark-project/scripts/fetch.py`
（`admit.py:4-8`），driver 通过 `main(namespace=...)` 拿到它的命名空间
（`admit.py:61-77` `fetch_namespace()`：以 path 加载，因目录名带连字符不可 import）。

模块常量：`REPO = admit.py 所在目录`（`admit.py:48`）、`MAX_SEAM_PASSES = 3`
（`admit.py:54`，单个接缝最多问 agent 几次）、`FETCH_SCRIPT`（`admit.py:58`）。

### 2.1 CLI

```text
python3 admit.py <source> [flags...]
```

`main()` 定义于 `admit.py:674-775`；`argparse`（`admit.py:683-722`）。

| 位置参数/flag | 默认 | 含义（代码依据） |
|---|---|---|
| `source` | 必填 | GitHub URL 或本地路径；URL 走 clone，本地路径走 copytree（`fetch.py:184-210`） |
| `--name NAME` | `None` | 工程名；缺省取 `Path(source).stem` 并剥 `.git`（`admit.py:732-733`） |
| `--configure` | `cmake -S {src} -B {src}/build -G Ninja` | 原生 CONFIGURE 命令（`admit.py:687-688`） |
| `--build` | `cmake --build {src}/build` | 原生 BUILD 命令（`admit.py:689-690`） |
| `--test` | `ctest --test-dir {src}/build` | 原生 VERIFY 命令（`admit.py:691-692`） |
| `--tree-subdir` | `build` | 构建目录（相对 source）；**同时也是「构建系统自身文件所在处」**（`admit.py:693-694`、§2.5） |
| `--prepare FILE` | `None` | 一次性 prepare ops 的 JSON **列表**；读入 `args.prepare_ops`（`admit.py:695-698`、`723-725`） |
| `--readmit` | off | 重证一个**已在** `benchmark/` 的工程；`source` 改指 benchmark 目录（`admit.py:699-702`、`729-730`） |
| `--facts FILE` | `None` | 工程声明的事实 JSON；相对路径对 source 解析（`admit.py:703-708`，经 `_project_input`） |
| `--declaration FILE` | `None` | 比较规则文件；**只传入，不搜索**（`admit.py:709-713`） |
| `--agent-cmd CMD` | `$ALCORPORA_AGENT_CMD`，再否则 `claude` | 接缝处调用 agent 的命令（`admit.py:714-718`、`80-93`） |
| `--max-agent-calls N` | `6` | 单个工程的 agent 调用上限 |（`admit.py:719-721`） |

**`{src}` 替换**：`native()` 对 configure/build/test 三行做 `line.replace('{src}', str(src))`
（`fetch.py:304`）。

**退出码**（`admit.py:28` 与 `bench.py:34-37`）：`0` legal、`1` not legal（含 REFUSED）、
`2` 用法错误。`--readmit` 在「不是 benchmark 目录」时返回 `2`（`admit.py:796-799`）。

### 2.2 首次入库流程（逐步骤）

`main()` 非 `--readmit` 分支（`admit.py:732-775`）：

1. `src_name = --name or Path(source).stem`，剥 `.git`（`admit.py:732-733`）。
2. `n = next_number(BENCH)`（`admit.py:734`；`fetch.py:85-101`）；`dest = BENCH/f'{n:03d}-{src_name}'`
   （`admit.py:735`）。
3. `dest` 已存在 → `REFUSED`，return 1（`admit.py:738-740`）。
4. `fetch(source, dest/src_name)`（`admit.py:742`）：
   - URL/`.git` 结尾 → `git clone --depth 1`，失败重试至多 3 次（`fetch.py:184-200`）；
   - 否则 `shutil.copytree(symlinks=True)`（`fetch.py:202-210`）；
   - 最后 `_fetch_submodules`（`fetch.py:211`、`135-169`）：查 `git submodule status
     --recursive`，按 `-+U` 前缀判「未就位」，`git submodule update --init --recursive`
     重试至多 3 次，仍缺则 `FetchError`。
   - `FetchError` → `shutil.rmtree(dest)` 后 `REFUSED`，return 1（`admit.py:743-753`）。
     （理由：copytree 先建 dest 再扫源，坏路径留下**空目录**会吞掉一个编号——
     `admit.py:744-750`。）
5. `src = dest/src_name`（`admit.py:754`）。
6. `_native_with_seams(...)`（`admit.py:755`；`391-435`）：跑 `native()`，失败开接缝 A。
   失败 → `record_row(..., native='no', ..., status='REFUSED', notes='does not build/verify natively')`，
   return 1（`admit.py:756-763`）。
7. `_prove_with_seams(...)`（`admit.py:765`；`490-539`）→ 步骤 3-4（§A/§B，见 §2.3）。
   - `proof.ok` → `record_row(n, src_name, **proof.columns)`，打印
     `LEGAL: <dest> holds the source, protocol.json, verification_plan.json`，return 0
     （`admit.py:767-771`）。
   - 否则 → `record_row(n, src_name, native='yes', notes=_row_note(proof), **proof.columns)`，
     return 1（`admit.py:772-775`）。
     **注意**：即使 §A/§B 失败，`protocol.json`/`verification_plan.json` 也已写盘（§2.3），
     因为失败本身是「下一个要开发的东西」。

### 2.3 步骤 3-4：§A 与 §B（`prove_legal`）

`fetch.py:440-575`（`prove_legal`）。返回 `Proof`（`fetch.py:339-388`，`__slots__ =
('ok','step','detail','columns','language')`）。`step` 取值五选一（`fetch.py:346-357`）：

| `step` | 触发 | 是否开接缝 |
|---|---|---|
| `'A'` | `extract_and_prove` 抛 `ExtractionError`（协议不能重放工程） | **否**（注释：这是 TOOL 缺陷，归 `alcorpora/`，`admit.py:474-476`） |
| `'plan'` | `plan.problems()` 非空（捕获的计划不可执行） | 是 → 接缝 `D`（`admit.py:484`） |
| `'ref'` | `ensure_reference` 返回 0（参考运行没抓到 golden） | 是 → 接缝 `D` |
| `'B-project'` | §B 在工程自身 build 上非 0 | 是 → 接缝 `E`（`admit.py:486`） |
| `'B-flat'` | §B 在重放（flat）树上非 0 | **否**（协议与构建互相矛盾，归我们，`admit.py:477-479`） |

执行体（`fetch.py:461-575`）：

1. `work = dest/'.work'`；`extract_and_prove(build, tree_root=src, work_root=work)`
   （`fetch.py:462-469`）——**§A**：从构建树读协议并证其可重放（§4.3 `extract`）。
2. `remedies` 非空 → `proto.prepare = list(remedies) + list(proto.prepare or ())`，
   再 `proto.save(dest/'protocol.json')`（`fetch.py:473-477`）。即「让 build 成功的
   prepare op」被记进协议，全新 checkout 可复现。
3. `capture_verification(proto, build, src, project_root=src, declaration=..., facts=...)`
   （`fetch.py:483-484`）——**P9**：从工程声明读验收计划（§3）。
4. `plan.problems()` 非空 → `Proof(False,'plan',...)`（`fetch.py:488-494`）。
5. `plan.save(dest/'verification_plan.json')`（`fetch.py:495`）。
6. 若 `plan.golden.source == 'reference_run'`（`fetch.py:498-533`）：
   - 构 `cfg`，`reference.plan_env(...)`，`env.tree = src.resolve()`；
   - `goldens = suite.ensure_reference(plan, env)`，为 0 → `Proof(False,'ref',...)`；
   - `drops = _measured_drops(plan, env, dest/'.work'/'volatiles')`
     （`fetch.py:391-421`：跑两次参考，第二次 shift `TZ`，经 `volatiles.declared_modes`
     /`uncovered`，只取不以 `<` 开头的形状），非空则 `_with_drops(plan, drops)` 并
     **再次** `plan.save(...)`（`fetch.py:528-533`）。
7. **§B on project**：`_run_plan(cli, [dest, '--tree', src, '--origin', origin])`；
   非 0 → `Proof(False,'B-project',...)`（`fetch.py:535-548`）。
8. **§B on replay**：`proto.save(flat/'protocol.json')`、拷 plan 到 `flat`，再跑一次
   `--tree flat`；非 0 → `Proof(False,'B-flat',...)`（`fetch.py:551-562`）。
9. 全过 → `proof.columns = dict(language, native='yes', build_protocol_a='yes',
   verify_on_project_b='yes', verify_on_replay_b='yes', status='PASS')`；
   **只有首次入库**（`notes` 非空）才写 `columns['notes']`（`fetch.py:565-574`）。

### 2.4 `_inner_source`：哪个目录是源码树

`fetch.py:586-613`。按**它持有什么**择树，而非按名字：

1. `dest` 自身有 `CMakeLists.txt`/`Makefile`/`configure` → 返回 `dest`（最小样例就是这种
   「benchmark 目录自身即源码」的布局）。
2. 否则在 `dest` 的子目录（跳过 `.` 开头与 `_OUTPUT_DIRS`，`fetch.py:582-583`：
   `{'origin_release', '.work', 'results', 'build', RESULTS_DIR}`，其中
   `RESULTS_DIR = 'benchmark_results'`）中找有构建标记的目录。
3. 再看 `CMakeLists.txt`/`Makefile`/`configure`（`configure` 用 `.exists()`）。
4. 兜底返回 `dirs[0]`；`dirs` 为空 → `FetchError`。
   `bench.py tree` 与 `--readmit` 都调它（§4.2）。

### 2.5 接缝（seam）

接缝 = 一个步骤 FAIL 后，流程**自己**去问 agent，且**只采纳「重跑该步能过」的答案**
（`admit.py:279-288`）。`seams.KINDS`（`seams.py:45-46`）：

```
('native_commands', 'prepare_ops', 'facts', 'declaration', 'protocol_gap')
```

`_SEAM_FOR_STEP`（`admit.py:483-487`）：

| 失败的 step | 接缝 | 可采纳的 kind |
|---|---|---|
| `plan` | `D` | `('facts','declaration')` |
| `ref` | `D` | `('facts','declaration')` |
| `B-project` | `E` | `('prepare_ops','facts','declaration')` |

接缝 A 走另一条路：`_native_with_seams`（`admit.py:391-435`）——`native()` 失败时循环
至多 `MAX_SEAM_PASSES` 次调 `_seam_native`（`admit.py:279-329`），采纳 `native_commands`
或 `prepare_ops`，重跑 `native()`；并要求 `tree_subdir` 真含构建系统
（`_tree_subdir_without_a_build_system`，`admit.py:353-370`），否则继续问。

`native_commands` 采纳是**整体替换**：未出现的 key 被**清空**而不是留默认
（`_apply_native_commands`，`admit.py:332-350`，「a statement about how this project
builds，不命名的部分也是陈述的一部分」）。

`protocol_gap`：不重试、不是失败，打印后停（`admit.py:309-316`、`638-643`）。
`AgentUnavailable` vs `SeamFailed` 分开报（`admit.py:373-388`）。答案按
`(seam, failure signature)` 缓存，签名只取失败的**形状**（step + 计数 + 失败 case 名），
不含易变值（`_failure_signature`，`admit.py:561-585`）。接缝 E 重复提问时必须给**全集**，
不能给增量（`_replace_not_extend`，`admit.py:588-617`）。

### 2.6 `--readmit`：重证

`_readmit()`（`admit.py:778-830`）：

1. `dest = Path(source).resolve()`；若 `dest` 名字前 3 位不是数字而其父目录是，则上移到父
   （`admit.py:793-794`，接受内层 checkout 的拼写）；仍非数字 → return 2（`admit.py:795-799`）。
2. `src = _inner_source(dest)`；`number = int(dest.name[:3])`（`admit.py:800-801`）。
3. `_clear_previous_build(src, tree_subdir)`（`admit.py:806`、`833-872`）：out-of-source
   整目录删除；**in-source** 只删构建系统**自己生成**的文件
   （`CMakeCache.txt`、`CMakeFiles`、`build.ninja`、`.ninja_deps`、`.ninja_log`、
   `cmake_install.cmake`），**不含手写 Makefile**。
4. `_native_with_seams`；失败 → **不写台账行**（「NOT RE-PROVED」，`admit.py:808-821`）。
5. `_prove_with_seams(..., notes=None)`（`notes=None` ⇒ 不改写行的描述列，`fetch.py:443-451`）。
6. `proof.ok` → `record_row(number, name, **proof.columns)`，return 0；否则打印
   `NOT RE-PROVED` 且**行不变**，return 1（`admit.py:825-830`）。

**首次入库与重证的关键差异**：首次失败会写一行（含 REFUSED）；重证失败**从不**改写已有行
（`admit.py:778-785`）。

---

## 3. 声明文件的 schema

### 3.1 `declaration.json` —— 比较规则

由 `_corpus_rules(declaration)` 读取（`extract.py:2249-2320`）。文件里是 **VALUES**
（JSON），写成代码会被按名拒绝（`extract.py:2278-2284`）。**顶层**：

| 字段 | 类型 | 读取处 | 含义 |
|---|---|---|---|
| `comparison` | object | `extract.py:2285` | 比较规则（下表） |
| `suite_jobs` | int | `extract.py:2317-2319` | suite 测量的宽度；**顶层**而非 `comparison` 下（`2311-2316` 说明为何） |
| `_comment` | array/string | 不读 | 人读说明（012 用它写 80 行依据） |

`comparison` 下：

| 字段 | 类型 | 读取处 | 语义 |
|---|---|---|---|
| `drop` | `[regex]` | `extract.py:2286-2287` | 整行丢弃的行形状 |
| `keep` | `[regex]` | `extract.py:2295-2296` | 白名单（只有声明的才比较） |
| `mask` | `[[regex, repl]]` | `extract.py:2297-2303` | 行内裁剪：先 regex 再替换；非 2 元组被跳过 |
| `rtol` | number | `extract.py:2304-2306` | 相对数值 slack |
| `atol` | number | 同上 | 绝对数值 slack |
| `section_pattern` | string | `extract.py:2307-2308` | 段定位 |
| `total_label` | string | `extract.py:2309-2310` | 合计行标签 |

缺省（`_lockstep_rules`，`extract.py:2323-2337`）：`drop=[]`、`rtol=0.05`、`atol=0.5`；
`keep`/`mask` **不声明就不出现**（空列表会被 plan schema 拒，`extract.py:2329-2336`）。

**真实样例**（`ALCorpora/.corpus-012/declaration.json:84-102`，NASTRAN-95）：

```json
"comparison": {
  "drop": [
    "^\\s*DATE:\\s+\\d{1,2}/",
    "^\\s*END TIME:",
    "^\\d",
    "USER INFORMATION MESSAGE 3028",
    "^\\s+B\\s+=\\s+\\d+\\s+BBAR\\s+=",
    "^\\s+C\\s+=\\s+\\d+\\s+CBAR\\s+=",
    "^\\s+R\\s+=\\s+\\d+",
    "^\\s*TIME ESTIMATE",
    "^\\s*\\d\\.\\d{3}(\\s+\\d\\.\\d{3})+\\s*$"
  ],
  "mask": [
    ["(IBASBF|IDBBAS|IDBADR)\\s*=\\s*\\S+", "\\1 = #"],
    ["^(\\s*\\d+\\s+)\\d+((?:\\s+0\\.0){3}\\s+\\S+\\s+\\S+\\s*)$", "\\1#\\2"]
  ],
  "rtol": 0.05,
  "atol": 0.5
}
```

**关键语义**（`SKILL.md` §V5 + `admit.py:116-137` 的 `_DECLARATION_DIAGNOSIS`）：
`drop`/`mask` 只作用于 `text_lockstep`/`field_assertion`（`fetch.py:424-437` 的
`_with_drops` 只给这两种断言追加 `drop`）。测量工具是 `bench.py evidence`（§4.2）。

**只读 `comparison` 下的三个键**：`_seam_prompt`（`admit.py:266-269`）对 agent 明说
「capture 只读 `drop`/`rtol`/`atol` 这三个，别的不读」——而代码实际还读 `keep`/`mask`/
`section_pattern`/`total_label`（`extract.py:2295-2310`）。**注释/提示与代码不一致，以
代码为准**。

### 3.2 `.corpus-013/declaration.json`（小样例）

`ALCorpora/.corpus-013/declaration.json:1-14`（MYSTRAN）：只有 `comparison.drop`（6 条正则）
+ `rtol=1e-05` + `atol=1e-08`，无 `_comment`。展示「最小形态」。

### 3.3 `facts.json` —— 工程运行所需的事实

由 `capture_verification` 消费（`extract.py:1949-1950` 接受 `str|Path|dict`）。
`seams.FACTS_KEYS`（`seams.py:61`）列出 capture **真正读**的键：

```
('artifact', 'field_model', 'chains', 'preparation', '_comment')
```

**顶层字段表**：

| 字段 | 读取函数 | 作用 |
|---|---|---|
| `preparation` | `_staging_facts`（`extract.py:2592-2604`）→ `_staging_for`（`2607-2664`） | 程序**跑起来**需要什么（环境、资源、配置） |
| `artifact` | `_declared_produced`（`2783-2797`）、`_golden_place`（`2800-2804`） | 每 case 写什么产物、golden 的名字 |
| `chains` | `_chains_from`（`2575-2589`） | 重启链：哪些 case 依赖哪个先前 case |
| `field_model` | `_case_list_assertions`（`2425-2446`） | 按列的表格模型（哪些 token 是物理量） |
| `_comment` | `_chains_from` 用作 `provenance`（`2589`） | 人读说明 |

`preparation` 的键（`seams.PREPARATION_KEYS`，`seams.py:67-69`）：

| 键 | `_staging_for` 行为（`extract.py`） |
|---|---|
| `home_env` | 生成 `{'op':'env','name':<home_env>,'value':'{home}'}`（`2621-2623`） |
| `resource_dir` | `proj.rglob(resource_dir)` 找目录；找不到 → **refuse**（`2624-2633`）；找到则 `{'op':'symlink','link':'{home}/<resource>','target':...}` |
| `scratch_subdir` | `{'op':'mkdir','path':'{home}/{case_id}/<scratch_subdir>'}`（`2634-2638`） |
| `config_env` | 与 `substitutions` 共用 `config_glob`；无 glob → refuse（`2641-2647`）；给出 `{'op':'env','name':<config_env>,'value':<config path>}`（`2653-2655`） |
| `config_glob` | 定位 config 文件的 glob；找不到 → refuse（`2648-2652`） |
| `substitutions` | `[[old,new]]`，生成 `{'op':'substitute','from':...,'to':'{work}/<name>','required':True,'replace':...}`（`2656-2659`） |
| `env` | `{name: value}`，逐个 `{'op':'env',...}`，按 key 排序（`2660-2661`） |
| `alias_upper` | 真则 `{'op':'alias','in':'{work}'}`（`2662-2663`） |

`artifact` 的键（`_declared_produced`/`_golden_place`）：

| 键 | 默认 | 作用 |
|---|---|---|
| `suffix` | `.out` | 每 case 产物 `{work}/{input.stem}<suffix>`，`as:'out'`（`2792-2793`） |
| `state_suffix` | 无 | 有则追加 `{work}/{input.stem}<state_suffix>`，`as:'state'`（`2794-2796`） |
| `golden_root` | `case_id` | golden 的根绑定（`2803`） |
| `golden_suffix` | `suffix` | golden 的后续（`2804`） |

`chains`（`_chains_from`，`extract.py:2575-2589`）：`{'order': {case: [依赖 case,...]},
'carry': <任意>}`；目录不存在的 entry → **refuse**（`2582-2587`）。产物
`{'order': <过滤后>, 'carry': ..., 'provenance': raw.get('_comment','catalogued by hand')}`。

**真实样例 A**（`benchmark/004-goldenChain/facts.json:1-9`）：

```json
{
  "artifact": {"suffix": ".out", "state_suffix": ".st",
               "golden_root": "case_id", "golden_suffix": ".out"},
  "chains": {
    "order": {"c2": ["c1"], "c3": ["c1", "c2"]},
    "carry": {"as": "state"}
  }
}
```

**真实样例 B**（`benchmark/005-goldenField/facts.json:1-11`）：

```json
{
  "artifact": {"suffix": ".out", "golden_root": "case_id", "golden_suffix": ".out"},
  "field_model": {
    "near_zero": 0.000001,
    "tables": [
      {"titles": ["QUANTITIES"],
       "rows": [{"match": {"first_int": true, "n_tokens": 4},
                 "fields": {"indices": [1, 2]}}]}
    ]
  }
}
```

**真实样例 C（preparation 全集）**（`ALCorpora/.corpus-012/facts.json:33-43`）：

```json
"preparation": {
  "home_env": "NASTRANHOME",
  "resource_dir": "dmap",
  "scratch_subdir": "../scratch",
  "config_env": "NASTRANCFG",
  "config_glob": "nastran.nml",
  "substitutions": [["dmap\\rf", "dmap/rf"]],
  "alias_upper": true
}
```

### 3.4 `prepare-ops.json` —— 一次性补丁

见 §7。

### 3.5 `protocol.json` —— 构建协议（`Protocol`）

`private_protocol.py`。**版本**：`PROTOCOL_VERSION = 1`（`64`）；异版本 refuse（`60-64`）。

> **形状勘误（代码为准）**：`ALCorpora/README.md:33-37` 称磁盘上是「JSON 数组，最后一个
> 元素是 node」。**代码与磁盘都不是这样**：`private_protocol.py:16-24` 明确是**对象**，
> `from_json` 接受 `dict|list`（`511`），而 012 的 `protocol.json` 顶层是
> `dict`（实测：`['protocol_version','capture','compile_commands','generated_inputs',
> 'products','build','prepare','own_roots','tests','support_files','comment']`）。
> `_NODE_KEY='protocol_version'`（`71`）只用于**识别**旧数组形。README 的这段是过期的。

顶层键（`Protocol` dataclass，`private_protocol.py:355-438`；`to_json` `482-510`）：

| 键 | 类型 | 语义 |
|---|---|---|
| `protocol_version` | int | 恒为 1 |
| `compile_commands` | `[CompileEntry]` | **编译数据库本体**（cc 四字段 + 本协议的 extras：`stem`/`provides`/`uses`/`language`/`preprocess`/`output`） |
| `products` | `[Product]` | 链接产物（`kind`∈`archive`/`exe`，`stems`/`libs`/`driver`/`flags`/`command`/`directory`/`rspfiles`） |
| `generated_inputs` | `[dict]` | 编译前必须先**生成**的源（每项含 `output`/`command`） |
| `own_roots` | `[str]` | 语料**自己**的源根；空 = 不收窄 |
| `tests` | `[dict]` | 构建系统登记的测试（经 `ctest --show-only=json-v1`） |
| `support_files` | `[dict]` | 构建需**已有**但非编译非生成的 `{path, content}` |
| `capture` | dict | `{tree, layout}`：`${TREE}` 指哪、in_source / out_of_source（`extract.py:1622-1625`） |
| `prepare` | `[dict]` | 一次性基础设施 ops（§7） |
| `build` | dict | `{flags:{policy,optimize}, ...}` 形状由 `normalise_build` 固定 |
| `comment` | str | 来源注释 |

**不变量**：`Protocol.problems()`（`583-642`）为 `[]` 才算良构。它检查：`${TREE}` 拼写
合法（`check_tree_invariant`，`592-596`）、`(stem,language)` 唯一（`601-607`）、
`generated_inputs` 有 `output`/`command`、`products` 的 `stems` 都被某编译条目定义
（`622-627`）、prepare op 有 `check` 和 `run`（`633-641`）。

### 3.6 `verification_plan.json` —— 验收协议（`VerificationPlan`）

`verification_plan.py`。`PLAN_VERSION = 1`（`52`）；异版本 refuse（`308-313`）。
顶层键（`241-274`，`to_json` `278-301`）：

| 键 | 类型 | 语义 |
|---|---|---|
| `plan_version` | int | 恒为 1 |
| `target` | dict | 被测产物：`{kind:'product', product, dirs}`（`Target`） |
| `protocol` | str | 归属的构建协议文件名（相对 plan） |
| `cases` | dict | case 列表来源（3 种形状之一） |
| `inputs` | dict | 每 case 的输入如何取 |
| `staging` | `[dict]` | 运行前 stage 的 op 列表（§7 的 op 词汇，来自 `preparation`） |
| `run` | dict | 如何跑：`{kind:'process', argv, cwd, exit_accept, case_timeout_s}` |
| `produced` | `[dict]` | 每 case 产出 `{name, as}`（`as`∈`out`/`state`） |
| `golden` | dict | golden 来源：`{source:'reference_run', root:'{origin}', path}` |
| `assertions` | `[dict]` | 判据列表（见下） |
| `chains` | dict | 重启链（同 §3.3） |
| `report` | dict | 如 `{repeats:1}` |
| `summary` | dict | **裁决门槛**：`{require_min:{pass:N}, require_zero:[...]}` |
| `provenance` | str | golden 的来路说明 |
| `comment` | str | 捕获来源 |

断言 kind（`_ASSERTION_KEYS`，`verification_plan.py:214`；捕获产两种，
`extract.py:2425-2446`）：`artifact`（存在性）与 `text_lockstep` / `field_assertion`
（比对文本/字段，带 `drop`/`keep`/`mask`/`rtol`/`atol`）。

**真实样例**（`benchmark/012-NASTRAN-95/verification_plan.json`）：

```json
"target":  {"kind":"product","product":"nastran.exe","dirs":["{tree}/source/mds"]}
"cases":   {"kind":"one_per_dir","root":"${TREE}/verification","exclude":["Archive"],
            "id":{"from":"dirname"},
            "input":{"name":"{stem}.inp","id_spelling":{"lower":true,"remove":"-"}},
            "skip_without_input":true}
"inputs":  {"from":"case_dir","exclude_suffix":[".out",".sof1",".txt"]}
"staging": [ {"op":"env","name":"NASTRANHOME","value":"{home}"},
             {"op":"symlink","link":"{home}/dmap","target":"<abs>/dmap"},
             {"op":"mkdir","path":"{home}/{case_id}/../scratch"},
             {"op":"env","name":"NASTRANCFG","value":"<abs>/bin/nastran.nml"},
             {"op":"substitute","from":"<abs>/nastran.nml","to":"{work}/nastran.nml",
              "required":true,"replace":[["dmap\\rf","dmap/rf"]]},
             {"op":"alias","in":"{work}"} ]
"run":     {"kind":"process","argv":["{target}","{input.name}"],"cwd":"{work}",
            "exit_accept":[0,2],"case_timeout_s":300}
"produced":[{"name":"{work}/{input.stem}.out","as":"out"}]
"golden":  {"source":"reference_run","root":"{origin}","path":"{case_id}/{input.stem}.out"}
"assertions":[{"kind":"artifact","path":"{out}","exists":true},
              {"kind":"text_lockstep","produced":"{out}","reference":"{golden}",
               "drop":[...9 条...],"mask":[[...],[...]],"rtol":0.05,"atol":0.5}]
"summary": {"require_zero":["diff","crash","timeout"],"require_min":{"pass":1}}
```

`problems()`（`verification_plan.py:365+`）是良构权威。最重要的检查：
`summary.require_min` 缺失/为空 → 拒绝（`382-387`）；其值必须 ≥1（`389-394`）；
`require_zero` 只能列 `VERDICT_KINDS`。

---

## 4. `bench.py` — 固定工具与验收 CLI

`bench.py` 是**唯一入口**（`bench.py:1-15`）：每个原子操作一个 subcommand，**全部委托**已有
实现，不另写等价逻辑（`bench.py:11-15`）。

### 4.1 CLI 与退出码

`main()`（`bench.py:492-504`）。`BENCH = REPO/'benchmark'`（`bench.py:50`）。
`_COMMANDS`（`bench.py:477-489`）：

| 子命令 | 参数 | 委托到 | 作用 |
|---|---|---|---|
| `extract` | `BUILD_DIR [--tree-root P] [--out F] [--work P]` | `onboard.extract.extract_and_prove` | **§A**：从构建树读协议并证其可重放（`bench.py:324-358`） |
| `capture` | `BUILD_DIR --declaration F [--protocol F] [--tree-root P] [--project-root P] [--facts F] [--out F]` | `capture_verification` + `VerificationPlan` | 读验收协议；`problems()` 非空则拒（`bench.py:361-424`） |
| `cases` | `DIR` | `alcorpora.verify.cli --list` | 计划发现的 case id，一行一个（`bench.py:427-443`） |
| `fetch` | `<url-or-path> [# admit.py flags]` | `admit.main(argv)`（无 `--readmit`） | **首次入库**（`bench.py:446-458`） |
| `tree` | `DIR` | `admit._inner_source` | 打印 `${TREE}` 所指目录（`bench.py:74-93`） |
| `wipe` | `DIR...` | 见下 | 把 benchmark 目录还原成 git 带来的样子（`bench.py:153-202`） |
| `plan` | `DIR` | `VerificationPlan.load` + `volatiles.declared_modes` | 计划是否可执行 + 声明了几条 drop/keep/mask（`bench.py:223-259`） |
| `verify` | `DIR` | `python3 -m alcorpora.verify.cli <DIR> --tree <tree_of> --origin <DIR>/origin_release` | **§B**：跑计划、打印裁决（**不清理**）（`bench.py:262-281`） |
| `evidence` | `DIR [--shift-date]` | `alcorpora.volatiles.main` | 跑两次参考，报「动了但未声明」的行形状（`bench.py:284-296`） |
| `row` | `DIR` | 读 `benchmark.csv` | 打印该工程的台账行（`bench.py:299-321`） |
| `admit` | `DIR [# admit.py flags]` | `admit.main(['--readmit'] + argv)` | **重证**（`bench.py:461-472`） |

退出码：`0` 成功、`1` 裁决失败、`2` 用法错误（`bench.py:34-37`）。无参数返回 2；
`-h/--help/help` 返回 0（`bench.py:494-497`）。子命令的用法错误（参数个数不对）一律
打印 usage 返回 2；找不到计划/文件返回 1。

### 4.2 验收判据与产物

- `verify` 的判据 = `alcorpora.verify.cli` 的退出码（`bench.py:278-281`）：`0` 计划 summary
  满足；`1` 否则；`2` 有 crash（不是 diff）（`verify/cli.py:160-167`）。
- `verify` **不清理**：清理由 `bench.py wipe` 和 `admit.py --readmit` 做
  （`bench.py:265-269`）。
- `capture` 的产物：`--out` 指定，缺省 `<build>/verification_plan.json`（`bench.py:421`）；
  写前 `plan.problems()` 非空则拒并返回 1（`bench.py:415-420`）。
- `extract` 的产物：`--out` 指定，缺省 `<build>/protocol.json`；成功打印
  `§A: N product(s) compared, OK`（`bench.py:354-357`）。
- `wipe`（`bench.py:153-202`）：对每个 `DIR`——
  1. `keep = {tree_of(d)}`，对 `_checkouts_in(d)` 各自 `_restore_checkout`
     （`git reset --hard` + `git clean -fdx` + `submodule foreach --recursive ...`，
     `bench.py:119-137`），并把 checkout 加进 `keep`；
  2. 遍历目录项：在 `keep` 或名为 `.git` 的跳过；`_git_brought(child)` 为真的
     `_restore_tracked`（`git checkout -- <name>`）；其余**删除**
     （`bench.py:186-201`）。
  「哪些是生成物」**不问名字列表，问 git**（`bench.py:52-69` 的长注释）。
- `tree`（`bench.py:74-93`）：唯一权威是 `admit.fetch_namespace()['_inner_source']`
  （`bench.py:84-85`）；`bench.py:79-83` 的 docstring 称重写这条规则曾对「构建标记在内层」
  的 make 工程判错（注释云云）。

### 4.3 `extract` / `capture` 背后的签名

- `extract_and_prove(build_dir, *, tree_root=None, comment='', work_root=None,
  jobs=8, project_root=None) -> (Protocol, CheckReport)`（`extract.py:1776-1796`）；
  `extract_protocol(...) -> Protocol`（`extract.py:1569-1634`，`verify=True` 时内部 `_prove`）。
- `capture_verification(proto, build, tree_root, *, project_root=None,
  declaration=None, facts=None) -> dict`（`extract.py:1909-1913`）。三种形状：
  `proto.tests` 非空 → registry；否则找 case list / case dirs，都找不到或无歧义地找到多个
  → refuse（`extract.py:1930-1932`、`1951-1953`）。

---

## 5. `fetch-benchmark-project` skill

`skills/fetch-benchmark-project/`：`SKILL.md`（206 行）+ `scripts/fetch.py`（673 行）。
`fetch.py` 是**机械半**，`admit.py` 是 driver（`fetch.py:649-669` 的 `main()` 加载
`admit.py` 并把 `globals()` 交过去，使 driver 读到的就是本模块对象、可被测试 patch）。

### 5.1 如何获取语料（`fetch()`，`fetch.py:172-211`）

| 来源形态 | 判定 | 做法 |
|---|---|---|
| `http://` / `https://` / `git@` 前缀，或 `.git` 结尾 | `fetch.py:184-185` | `git clone --depth 1 <source> <dest>`，失败重试至多 3 次；每次重试前若 `dest` 存在先删（`187-199`） |
| 其它 | `fetch.py:201-210` | `shutil.copytree(source, dest, symlinks=True)`；`OSError` → `FetchError` |

**pin 版本**：只用 `--depth 1`（浅克隆，取默认分支 HEAD）——代码里**没有** branch/tag/commit
参数，`待确认`：pin 到具体 revision 由调用方在 URL 中指定（如 `#tag`），代码不解析。
（`readmit_012_013.sh:5-10` 注释提到 012/013 是用「本地镜像的**同一上游 revision**」手工
materialize 的——这是脚本的注释，非本仓代码行为。）

### 5.2 submodule 处理（`_fetch_submodules`，`fetch.py:135-169`）

- 先 `_submodule_report(dest)`（`108-120`）：**先测 `.git` 是否存在**（否则 git 会向上找到
  父仓库的 submodule），再 `git submodule status --recursive`。
- `_outstanding`（`123-132`）：行首 `-`（未初始化）/`+`（错 commit）/`U`（冲突）为未就位；
  **不查文件系统**，因为未初始化的 submodule 会留下**空目录**（「目录存在」对这正是真）。
- 循环至多 `retries=3`：有未就位则 `git submodule update --init --recursive`，重查；
  仍缺 → `FetchError`（`165-169`）。
- 非 checkout（无 `.git`）或无 submodule → 直接返回。

### 5.3 `fetch.py` 的其它机械操作

| 函数 | 行 | 作用 |
|---|---|---|
| `record_row` | 43-82 | 写/更新 `benchmark.csv` 一行（§10） |
| `next_number` | 85-101 | 最小未占用号 |
| `run(shell_line, cwd)` | 214-220 | 跑一条 shell 行（不是 argv），返回 `(ok, stdout+stderr)` |
| `_prepare_done(op, src)` | 223-239 | prepare op 是否已应用（§7） |
| `_clean_stale_products` | 242-272 | 手写 Makefile 树：对每个 `Makefile`/`makefile` 跑 `make -C <dir> clean`（best-effort）；CMake/ninja 树跳过 |
| `native(src, args)` | 275-309 | 步骤 1-2：先跑未完成的 prepare ops，再 `_clean_stale_products`，再依次跑 `configure/build/test`（`{src}` 替换），任一失败即返回 |
| `_language(proto)` | 312-319 | 从 `proto.compilation` 的 `language` 计数取多数 |
| `_inner_source` | 586-613 | 哪是源码树（§2.4） |
| `_declared` | 616-632 | 声明路径解析：绝对路径原样；相对路径先按 CWD，不存在则对 `src` |
| `_require_present` | 635-645 | 声明文件不存在 → `FetchError`（按名拒绝，不给 traceback） |

**注意**：`native()` **不处理 submodule**（`fetch.py:283-284`）——那是 fetch 的事。

---

## 6. `onboard-project` skill（`scripts/onboard.py`）

`skills/onboard-project/`：`SKILL.md`（405 行）+ `scripts/onboard.py`（341 行）+
`reference/{protocol,verification-plan}-template.json` + `tests/`。它是**唯一**检查语料
构建系统的地方，每语料跑一次（`onboard.py:4-8`）。

### 6.1 CLI（`_parse`，`onboard.py:100-148`）

```text
python3 onboard.py <build_tree> [flags...]
```

| 位置参数/flag | 默认 | 含义 |
|---|---|---|
| `build_tree` | 必填 | 构建系统运行的目录（`onboard.py:102-105`） |
| `--tree-root` | build tree 的 parent | `${TREE}` 的含义（`106-109`） |
| `--out` | `<tree-root>/protocol_fortran.json` | 协议写哪（`110-112`） |
| `--config` | `None` | 要把协议路径 **MERGE** 进的语料 config（`113-115`） |
| `--comment` | `''` | 注释 |
| `--declaration` | `None` | 比较规则文件（**只传入不搜索**，`116-120`） |
| `--facts` | `None` | 工程声明的事实 JSON（`121-124`） |
| `--prepare` | `None` | 一次性 prepare ops 的 JSON **列表**（`125-131`）；必须 list（`165-166`） |
| `--build` | `None` | `build` 段的 DECLARATIONS JSON 对象（`132-137`）；必须 dict（`180-181`） |
| `--skip-plan` | off | 只捕获构建协议，不捕获验收计划（`138-141`） |
| `--project-root` | `None` | 工程自身 checkout，用于读 `.gitmodules`（读它 **vendored** 了什么）（`142-147`） |

### 6.2 流程（`main`，`onboard.py:151-258`）

1. `tree = build_tree.resolve()`；`root = tree.parent`（或 `--tree-root`）（`153-154`）。
   **不做构建系统检查**——能否读由 extractor 决定（`156-160`）。
2. `--prepare` 读成 list；`--build` 读成 dict；补默认 policy flags：
   `flags.setdefault('policy', list(DEFAULT_POLICY_FLAGS))`
   （`onboard.py:177-184`）。`DEFAULT_POLICY_FLAGS = ('-falign-functions=64',
   '-DF2C_NO_BLAS')`（`onboard.py:56`）——deepf2c-wide，不来自语料 config（`49-56` 说明）。
3. `extract_protocol(tree, tree_root=root, comment, project_root, prepare=declared, cfg=build)`
   （`186-188`）；`ExtractionError` → `REFUSED`，return 1（`189-194`）。
4. `proto.problems()` 非空 → `REFUSED`，return 1（`196-202`）。
5. 打印单元统计，`proto.save(out)`（`204-213`）。
6. `base = project_root` 或（tree 名为 `build` ? tree.parent : tree）（`220-221`）；
   `proto.prepare` 非空 → `_run_prepare`（`222-225`，§7）。
7. 除非 `--skip-plan` → `_capture_and_prove_plan`（`227-230`，§6.3）。
8. `--config` 非空 → 把 `policy_flags` / `optimize` 从协议**拷进** config 并写回
   （`232-256`）——方向是「协议是权威，config 由它生成」。

### 6.3 `_capture_and_prove_plan`（`onboard.py:261-302`）

1. `capture_verification(proto, build, root, project_root, declaration, facts)`
   ；`ValueError`/`ExtractionError` → `REFUSED`，return 1（`278-288`）。
2. `plan.problems()` 非空 → `REFUSED`，return 1（`290-297`）。
3. `plan.save(root/'verification_plan.json')` → `_run_plan_against_reference(plan_path)`
   （`299-302`）。

### 6.4 `_run_plan_against_reference`（`onboard.py:305-337`）

`cli.main([str(plan_path.parent)])`。`rc==0` → `PASS`，return 0；否则 `FAIL`，return 1。
异常 → 报 `NOT self-verified`（不是 pass），return 1。**关键**：指向计划**写出**的目录，
不是原始 build tree 的子目录（`311-320` 解释为何）。

### 6.5 模板文件

`reference/protocol-template.json` 与 `reference/verification-plan-template.json` 是带
`_README` 的**注解形状**（每个字段带 `_README`）。`protocol-template.json` 顶层含
`_README` 与被注解的 `_protocol_version`/`_capture`/`_products`/`_generated_inputs`/
`_own_roots`/`_tests`/`_support_files`/`_prepare`/`_build`；剥掉所有 `_` 前缀键后是一个
`problems()` 接受的协议（`SKILL.md:49-53`）。`verification-plan-template.json` 同理
（顶层 `_README` + 被注解键）。

**`prepare` 模板样例**（`protocol-template.json`，实测）：

```json
{"op":"patch","check":{"shell":"grep -q -- -fallow-argument-mismatch Makefile"},
 "run":"sed -i 's|^FFLAGS|FFLAGS += -fallow-argument-mismatch\\nFFLAGS|' Makefile"}
```

### 6.6 与 overview 的分工

`SKILL.md` 讲「方法/契约」与「怎么扩展工具」；`onboard.py` 是 CLI 实现。本文只覆盖
CLI/流程；`SKILL.md` 的 V1-V5 方法论（尤其 §V5 的 volatile 行测量）不在此复述。

---

## 7. `.corpus-<NNN>/` 暂存约定、prepare-ops 与 prepare 段

### 7.1 `.corpus-<NNN>/` 是什么

`.gitignore:32-35`：**逐语料的参数**（prepare ops、run facts、比较规则、verify driver）
「由 `regress.sh` 写出」，**放在 `benchmark/` 之外**，这样 `bench.py wipe`（把 benchmark
目录还原成 checkout）不会删掉它们。`.gitignore:35-36` 忽略 `.corpus-012/` 与
`.corpus-013/`。

`<NNN>` 是入库号，与 `benchmark/<NNN>-<name>/` 对应。本 checkout 实测：

| 目录 | 文件 | 用途 |
|---|---|---|
| `.corpus-012/` | `declaration.json` | NASTRAN-95 的比较规则（§3.1 样例） |
| `.corpus-012/` | `facts.json` | NASTRAN-95 的运行事实（§3.3 样例 C） |
| `.corpus-012/` | `native-verify.sh` | 参考验证驱动（§8） |
| `.corpus-012/` | `prepare-ops.json` | NASTRAN-95 的 5 条一次性补丁（§7.2） |
| `.corpus-013/` | `declaration.json` | MYSTRAN 的比较规则（§3.2） |

这些路径**不是**由 `admit.py`/`bench.py` 约定的固定名——它们由 `readmit_012_013.sh`
（`readmit_012_013.sh:22-25`、`29-34`）在命令行上显式指定。所以 `.corpus-<NNN>/` 是一个
**人工/脚本约定**，不是代码里的常量。文件名约定：`declaration.json` 同时也是
`_project_input`（`admit.py:438-467`）在某 flag 缺省时会在 **source 根**查找的名字
（`facts.json`、`declaration.json`）——注意它找的是「source 根」，不是 `.corpus-<NNN>/`。
`待确认`：`.corpus-<NNN>/` 的命名/位置是否由（gitignored 的）`regress.sh` 固定。

### 7.2 `prepare-ops.json` 的 schema

顶层是 **JSON 列表**，每项一个 op（`admit.py:725` `json.loads`；`onboard.py:163-166`
`--prepare` 要求 list）。op 的字段：

| 字段 | 类型 | 语义 |
|---|---|---|
| `op` | str | op 名（仅用于日志/标识，见 `onboard.py:89` 的 `prepare[{op.get("op")}]`） |
| `check` | str 或 dict | **是否已应用**（缺 check ⇒ 每次都跑，`fetch.py:230-232`） |
| `run` | str | **应用它**的 shell 行 |

`check` 的三种形态（`fetch.py:223-239` `_prepare_done`）：

1. `check` 是 **str** → 当 shell 行跑，退出 0 = done。
2. `check == {'shell': '<line>'}` → 同 1（`fetch.py:235-236`）。
3. `check == {'path': ..., 'exists': bool}` → 按路径存在性判定（`exists` 默认 true，
   `fetch.py:237-239`；为 false 时「路径不在 = done」）。

**`onboard.py` 只认第 3 种**（`_prepare_is_done`，`onboard.py:59-71`：只读
`check['path']`/`check['exists']`）。因此 `onboard.py --prepare` 的 op 必须用 `{path,
exists}` 形态；`admit.py --prepare`（经 `fetch.py`）三种都认。这是两个入口的**真实差异**，
写 `.corpus-012/prepare-ops.json` 时选的是**字符串 shell check**（适配 `admit.py`）。

**良构性**：`Protocol.problems()` 要求每个 op 有 `check` 和 `run`（`private_protocol.py:633-641`）：
无 `check` → 「runs on every build」；无 `run` → 「can never satisfy its own check」。两者都 refuse。

**真实样例**（`ALCorpora/.corpus-012/prepare-ops.json:1-17`，实为 5 条）：

```json
[
  {"op": "mis_makefile_uses_posix_delete",
   "check": "grep -q '^DELETE = rm' source/mis/Makefile",
   "run": "sed -i 's/^DELETE = del/DELETE = rm/' source/mis/Makefile"},
  {"op": "mis_allows_argument_mismatch",
   "check": "grep -q fallow-argument-mismatch source/mis/Makefile",
   "run": "sed -i 's/-fcray-pointer/-fcray-pointer -fallow-argument-mismatch/' source/mis/Makefile"},
  {"op": "mds_makefile_uses_posix_delete", "...": "..."},
  {"op": "mds_uses_the_dialect_flags_its_sources_need", "...": "..."},
  {"op": "mds_makefile_paths_are_posix", "...": "..."}
]
```

### 7.3 prepare 段的执行语义

**执行点一：接缝/`native()`**（`fetch.py:275-309`）。对每个**已声明** op：若 `_prepare_done`
为真则跳过，否则跑 `run`；失败 → **原地报错并停**（不是吞掉，`fetch.py:293-299`）。执行
顺序：**先 ops、再 `_clean_stale_products`、最后 configure/build/test**（`fetch.py:300-308`）。

**执行点二：`onboard.py` 的 `_run_prepare`**（`onboard.py:74-97`）。对 `proto.prepare` 每个
op：`_prepare_is_done` 为真 → 打印 skip；否则 `subprocess.run(op['run'], shell=True,
cwd=base)`；失败则打印并 return 非 0（停）。`base` = project_root 或（tree 名为 `build` ?
tree.parent : tree）（`onboard.py:220-221`）。

**执行点三：协议自身的 `prepare` 段**。`native()` 记录的是 `args.prepare_ops`
（`fetch.py:287`）；`prove_legal` 把「让 build 成功的 remedies」并入 `proto.prepare` 后再
`save`（`fetch.py:473-477`）。所以协议里的 `prepare` = 声明的 ops + 接缝采纳的补丁，全带
`check`，全新 checkout 可复现构建。

**幂等性来源**：唯一机制是 `check`；没有 `check` 的 op 每次都会跑（`fetch.py:230-232`）。
「跑至多一次」指同一棵树上的重复调用（`onboard.py:78-83` 注释云云，代码见 `87-90` 的 skip）。

---

## 8. `native-verify.sh` —— 参考构建/验证脚本

角色：`--test` 参数指向的一个 **shell 脚本**，作为工程「自带验证」的驱动。当工程树内没有
可用的验证驱动时，写一个并把它放进 `.corpus-<NNN>/`（或工程旁），这是「per-project research
result」（`SKILL.md` fetch 版 §Procedure、`fetch.py` 的 `run` 是 shell 行故可 `sh <file>`）。

**真实样例**（`ALCorpora/.corpus-012/native-verify.sh:1-13`，NASTRAN-95）：

```sh
r=$PWD; o=${TMPDIR:-/tmp}/nv-$$; i=0
for inp in verification/D*/*.inp verification/T*/*.inp; do
    [ -e "$inp" ] || continue
    i=$((i+1)); c="$o/$i"; mkdir -p "$c"
    for f in "${inp%/*}"/*; do
        case "$f" in *.out) ;; *) cp "$f" "$c"/ 2>/dev/null ;; esac
    done
    ( cd "$c" && NASTRANHOME="$r" NASTRANCFG="$r/bin/nastran.nml" \
        "$r/source/mds/nastran.exe" "${inp##*/}" >/dev/null 2>&1 )
    s=$?; [ "$s" -le 2 ] || { rm -rf "$o"; exit 1; }
done
rm -rf "$o"
[ "$i" -gt 0 ]
```

调用方：`readmit_012_013.sh:22-25` 把 `--test "sh $C12/native-verify.sh"` 传给
`bench.py admit`。它由 `fetch.native()` 作为 `args.test` 跑（`fetch.py:301-308`），只要求
退出码为 0。**它只用于步骤 1-2（原生验证），不参与 §A/§B。**

---

## 9. `benchmark.csv` —— 台账

### 9.1 列（`CSV_COLUMNS`，`fetch.py:38-40`）

| 列 | 类型 | 谁写 | 含义 |
|---|---|---|---|
| `number` | `%03d` | `record_row`（`fetch.py:70`） | 入库号 |
| `name` | str | `record_row`（`fetch.py:71`） | 工程名 |
| `language` | str | `proof.columns['language']`（`fetch.py:566`，来自 `_language`） | 主导源语言 |
| `build_system` | str | **人工/描述** | 构建系统（如 `CMake+Ninja`、`make`） |
| `verification` | str | **人工/描述** | 验收方式（如 `ctest`、`golden`、`nastran on 132 decks`） |
| `native` | `yes`/`no` | `record_row`（`fetch.py:759`、`773`） | 步骤 1-2 是否过 |
| `build_protocol_a` | `yes`/`no` | `Proof.columns`（`fetch.py:467` 等） | §A 是否过 |
| `verify_on_project_b` | `yes`/`no` | `Proof.columns` | §B 在工程自身 build 上是否过 |
| `verify_on_replay_b` | `yes`/`no` | `Proof.columns` | §B 在重放树上是否过 |
| `status` | `PASS`/`REFUSED`/`FAIL_B_PLAN`/`FAIL_B_REF`/`FAIL_B_FLAT` | `Proof.columns`/`record_row` | 总状态 |
| `notes` | str | 首次入库写；重证保留（`fetch.py:565-574`） | 描述/失败摘要 |

### 9.2 写语义（`record_row`，`fetch.py:43-82`）

- 以 `number` 为 key 读入已有行（`fetch.py:59-67`）。
- **UPDATE 是 MERGE**：caller 没传的列保留旧值（`fetch.py:68-69`）——因为行里有两类事实：
  VERDICT 列（运行产出）与 DESCRIPTIVE 列（`language`/`build_system`/`verification`/
  `notes`，说工程**是什么**）。`fetch.py:50-57` 说明为何（一次 blanking 把
  `Fortran,CMake+Ninja,ctest` 变成 `fortran,,`）。
- `number` 以 `%03d` 重写；`name` 覆盖；按号排序写出。
- `lineterminator='\n'`（`fetch.py:76-79`），避免 csv 默认 `\r\n` 使整文件在 diff 中变红。

### 9.3 当前内容

`benchmark/benchmark.csv` 现有 19 行（`001`…`019`），全部 `PASS`。其中 `001-005` 是
minimal samples（`notes` = `minimal sample ...`），`006-019` 是真实工程
（`notes` = `fetched from source` 或具体描述）。**本 checkout 只 materialize 了 001-005 与
012-014**（`ls -d benchmark/*/`）；006-011、015-019 的目录不在盘上（gitignored、未落盘），
它们的存在只由 CSV 这一行记录体现。

---

## 10. 与既有文档的差异 / 待确认

| 事项 | 代码结论 | 文档差异 |
|---|---|---|
| `protocol.json` 形状 | **JSON 对象**（`private_protocol.py:16-24`、`from_json` `511`、012 磁盘实测） | `ALCorpora/README.md:33-37` 称「JSON 数组 + 最后 node」——**过期**；`_NODE_KEY`（`64` 附近 `71`）只用于识别旧数组形 |
| `capture` 读哪些比较键 | 代码读 `drop`/`keep`/`mask`/`rtol`/`atol`/`section_pattern`/`total_label`（`extract.py:2286-2310`） | `_seam_prompt`（`admit.py:266-269`）对 agent 说「只读 drop/rtol/atol」——**提示与代码不一致** |
| `--prepare` 的 `check` 形态 | `fetch.py` 认 3 种（str / `{shell}` / `{path,exists}`）；`onboard.py` 只认 `{path,exists}` | 无文档；本文 §7.2 是唯一汇总 |
| 004/005 的 `protocol.json`/`verification_plan.json` | **不在盘上**（gitignored 生成物，本 checkout 未重证） | 任务书称其为样例；本文改以 012 的磁盘文件为完整样例 |
| `.corpus-<NNN>/` | 人工/脚本约定，非代码常量 | 只在 `.gitignore` 注释与 `readmit_012_013.sh` 出现 |
| `docs/pdd/overview.md` | 写作本文时**尚未落盘**（并行任务负责） | `docs/pdd/README.md` 已把它列为索引项；本文不假设其内容 |
| pin 具体 revision | `fetch()` 只做 `--depth 1`，无 branch/tag/commit 解析 | `待确认`：是否要求调用方在 URL 里带 revision |

---

## 11. 一页速查

```bash
# 首次入库（工程非 CMake 时必须显式给命令，--configure "" 表示无需 configure）
python3 bench.py fetch <url-or-path> --name X \
    --configure "" --build "make -C source/mis" --tree-subdir source \
    --test "sh .corpus-012/native-verify.sh" \
    --prepare .corpus-012/prepare-ops.json \
    --facts   .corpus-012/facts.json \
    --declaration .corpus-012/declaration.json

# 重证（清空 → 重证一行）——清构建由 admit.py 自己做
python3 bench.py admit benchmark/012-NASTRAN-95 --configure "" \
    --build "make -C source/mis && make -C source/mds" --tree-subdir source \
    --prepare .corpus-012/prepare-ops.json --facts .corpus-012/facts.json \
    --declaration .corpus-012/declaration.json --test "sh .corpus-012/native-verify.sh"

# 单个原子操作
python3 bench.py tree     DIR                      # ${TREE} 是哪
python3 bench.py extract  <build> [--out F]        # §A
python3 bench.py capture  <build> --declaration F  # 读验收协议
python3 bench.py cases    DIR                      # case id 列表
python3 bench.py plan     DIR                      # 计划可执行？声明了几条规则？
python3 bench.py verify   DIR                      # §B（不清理）
python3 bench.py evidence DIR --shift-date         # 两次参考，未声明的行形状
python3 bench.py row      DIR                      # 台账行
python3 bench.py wipe     DIR...                   # 还原成 git 带来的样子
```
