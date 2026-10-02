# 层 3 协议设计 — 语料驱动增量收敛的行为超集

> 状态:设计稿(2026-10-02)。本文只设计**层 3**(onboard-corpus skill)产出的两个协议;
> 层 2(`scripts_v2/`)的适配**等协议稳定后**再做。

## 0. 原则(来自作者,一体三条)

- **A 超集/并集**:层 3 是各语料处理流程的**并集/超集**。机制必须在 skill 里;语料差异 =
  **可空声明**(不需要打补丁的语料,补丁栏为空)。
- **B 第一性原理 + 先执行一遍**:skill 先**调研并真的执行一遍**语料的构建与验证,再据实形成
  两个协议。构建协议必须是 **cc 的超集**(层 1 拿它当 cc 用)。不同语料方法各异,但构建/验证
  行为**有不变量** → 协议 = **包含所有可能行为的信息超集**。
- **C 增量收敛**:协议不够时**先改层 3、稳定后再改层 2**;变更是**递增**的;**语料越多,协议越
  收敛到完全通用**。

**稳定判据**:三个语料都能生成**统一形式**且**信息完整**的协议。

## 1. 协议 vs 配置:一条界线

| | 归属 | 内容 | 性质 |
|---|---|---|---|
| **协议**(层 3 产出) | 语料的**构建/验证事实** | 单元、产物、生成源、模块图、补丁/overlay/optimize、捕获树、验证用例与判据 | 随语料走、确定性、机器无关 |
| **配置**(部署事实) | **本机** | 用哪棵树、产物落哪、setup 脚本、runtime include | 机器相关 |

现状违反:不少**构建行为**还留在 config(`overlay`/`optimize`/`origin_instance`/`include_dirs`/
`module_dirs`),应按 §3 上提进协议。

## 2. 交付物 = 协议模板;skill 的工作 = 往模板里填空

**作者指示**:先设计**协议模板**;模板合理后,skill 的工作就是**往模板里填空**;
**现在用语料反推这个模板**。两条硬约束:
- 构建协议模板 **必须能当成 cc 用**(层 1 拿它当 compile database);
- 模板的示例**必须自洽**(剥掉 `_` 注释键后被 `problems()` 接受)。

交付物 = `.github/skills/onboard-corpus/reference/protocol-template.json`。
**每个语料都产出同一组顶层段**,空段显式给 `[]`(非省略),使"统一形式"可被机器校验:

```jsonc
{ "protocol_version": 1,
  "capture":          {tree, layout},        // 协议从哪棵树捕获(决定 ${TREE})
  "compilation":      [ ... ],               // cc 超集:directory/command/file/output + stem/variant/provides/uses/preprocess
  "generated_inputs": [ ... ],               // 空 = 不生成
  "products":         [ ... ],               // kind(exe|archive)/members|objects/libs/driver
  "build":            {flags:{optimize,policy}, module_dirs, include_dirs},
  "prepare":          [ {op, check, run} ],  // 幂等:check 成立则跳过(空=无需)
  "own_roots":        [],                    // 空 = 全部是语料自己的
  "tests":            [ ... ],               // 空 = 无注册测试
  "support_files":    [ ... ],               // 空 = 无
  "comment":          "..." }
```

现在正是**用语料反推模板**:上述字段是 `nastran`/`mystran`/`lapack` 三份真实协议的
**字段并集**(`compilation` 9 键、`products` 6 键、`generated_inputs` 3 键、
`tests` 4 键、`support_files` 2 键),再补上语料暴露、当前 schema 还没有的机制段
(`capture`/`build`)。

**统一性由校验强制**:`problems()` 增补「所有顶层段必须存在(可空)」;新增
**协议模板一致性测试** `scripts_v2/tests/test_the_protocol_template_is_a_protocol.py`
(剥 `_` 键后被 `problems()` 接受 / 声明每一段 / 不含语料名 / 能当 cc 读)。

## 3. 目标:统一的验证协议形状(现况已接近)

顶层段已统一(`target/cases/inputs/staging/run/produced/golden/assertions/report/summary`)。
三语料的差异位:

| 维度 | nastran | mystran | lapack |
|---|---|---|---|
| `target.kind` | product | product | tree |
| `cases.kind` | one_per_dir | case_list | build_system_tests |
| `run.kind` | process | process | suite |
| `golden.source` | reference_run | reference_run | none(self-verifying) |
| `assertions` | artifact+text_lockstep | artifact+field_assertion | self_report×2 |
| `staging` | env/symlink/mkdir/substitute/alias | [] | [] |

这些差异是**离散枚举的行为不变量**,已是"超集"形态 → 基本达标。缺口在**判据来源**:
`drop`/`field_model`/`chains`/`artifact`/`preparation` 现在来自 `facts_<corpus>.json`
(层 3 的**声明**),方向对但文件散;应作为**协议内联声明**或统一的一个 declaration,
由抽取器统一读取(见 §4)。

## 4. facts → 全部从项目派生(自包含原则)

**原则(作者)**:一个合法语料是**自包含**的 —— 构建/验证所需的信息**没有不能从项目中获取的**。
因此**不存在"必须外部人工声明"的事实**,`facts_<corpus>.json` 这类外部文件在原则上就不该存在
(与「facts 彻底删掉,全靠抽取器」一致)。凡"抽不出来",是**抽取器不够/位置不对**,而非语料没写。

| 事实 | 项目内的来源(抽取代之声明) |
|---|---|
| `comparison.drop` | 跑参考两遍,不一致的行即易变(项目行为) |
| `artifact.suffix`/`golden_suffix` | 跑参考,观察它写出什么文件 |
| `field_model` | 读语料**自己的**验证/自检读取器 |
| `suite_jobs` | 读语料**自己的** ctest/构建配置 |
| `optimize` | 读语料**自己的** CMake 优化级差(如 CheckLAPACKCompilerFlags) |
| `preparation`(env/资源/scratch) | 读语料**自己的**程序配置(如 nastran.nml) |
| `chains`(重启链) | 在语料**自己的**文档/demo 说明/输入卡里;旧"不可派生"结论须重审 |

**skill 必须先执行一遍**(§0-B),因为**观察运行结果是抽取的主手段**。
`facts_*` 的每一项都要找到项目内的来源并改为抽取;找不到即视为抽取器缺口,而非回退声明。

## 5. 迁移(递增,语料驱动)

只由**新增语料暴露的缺口**触发;每步:改层 3 → 三语料重生成统一协议 + 两自验证过 → 层 2 适配。

1. **统一形状**:抽取器始终产出 §2 全部顶层段(空段显式);补模板一致性测试 + `problems()`。
2. **`capture` 段**:把"协议捕获树"写进协议。**不变量:`${TREE}` = 构建树**(`infer_tree_root`
   的规则,含 MYSTRAN「构建树内无自有源则上移」特例)。已实证的两面:
   - 抽取器**推断是对的**;错在调用方 `--tree-root` 多/少一层(外源构建下 `--tree-root`
     指向源码 checkout 而非 `build/` → `${TREE}` 错一层 → 3489 个生成源重定根到不存在的位置)。
   - 因此 `capture.tree` 记录**观察到的**构建树;部署侧 `origin_instance` 必须**等于**它
     (实测:外源 fresh 协议配 `origin_instance=origin_release/build` 才自洽,配 `origin_release`
     则 converter 与 builder 各选一个根、落点分歧)。skill **不要覆盖** `--tree-root`。
3. **`prepare` 段(幂等)**:**已落地**。每个 op 带 **`check`**(语料自己的「已完成」判据)→ 成立则
   **跳过**,最多执行一次(`problems()` 拒绝无 `check`/无 `run` 的 op)。子模块 op **由项目自己的
   `.gitmodules` 派生**(`capture_prepare`,`git config -f` 读),项目无法自述的(移植补丁)由 skill 经
   `--prepare` 声明;声明项排在派生项之前,保持"补丁先于取 submodule"的顺序。
4. **`build` 段**:**已落地**。形状固定在协议边界(`BUILD_SECTIONS`,`normalise_build`):`flags`
   (`optimize`/`policy`)+`module_dirs`+`include_dirs` 恒在,空即空。`module_dirs`/`include_dirs`
   由记录命令的 `-J`/`-I`(两种拼写)**观察**得到(不声明,免与构建漂移);`policy`/`optimize` 无法
   观察,作为**声明**经 `cfg`(或 `--prepare` 之外的 config)传入。含 `${TREE}` 的落点随协议迁移,
   之外的是项目自有源(绝对)。
5. **消除 `facts_*`**:每一项改从**项目内**来源抽取(§4);抽不出的按"抽取器缺口"处理,
   而不是回退为声明。目标:仓库里**没有** `facts_<corpus>.json`。
6. 每步后跑 `onboard` 三语料,断言「统一形状 + 信息完整 + 两自验证 PASS」。**已实测**:三语料
   各产出 §2 全部 11 段、`build` 键集一致、`problems()` 空;`prepare` 在 MYSTRAN 上派生 5 个
   submodule op、NASTRAN/LAPACK 为空(其各自声明后即可用)。

## 6. 验收

- 三语料协议**顶层段集合相同**、每段字段集合相同(空段显式)。
- `problems()` 全空;模板一致性测试过。
- **自包含**:构建/验证所需信息**全部从项目取得**;仓库无 `facts_<corpus>.json`。
- 两自验证:构建协议重放编译成功;验证协议在参考上判词 = 语料自身基准。
- 层 2 在**不引入任何语料名**的前提下跑通(见后续层 2 任务)。
