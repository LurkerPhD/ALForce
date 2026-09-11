> **STATUS: v1-era master plan.**
> Recovered from branch `module_unify`. Its execution order (5 → 5.5 → 1 → 2 → 3 → 4)
> is the approved order, but several premises have moved on this branch:
> * the SAVE / PARAMETER performance regression it attributes to Phase 2 was
>   actually **code-layout phase** (64-byte function alignment); see
>   `tests/perf/repro_code_alignment/` and the Efficiency Criterion in AGENTS.md.
> * `f2c_arg` does not exist on this branch; PARAMETER is already a
>   program-unit-scoped `constexpr` (0c1d72aa).
> * global 64-byte alignment is now fixed build policy, and the acceptance line
>   is `<= 1.02` vs `all_pass`.
> Treat §八 (unattended contract) and the audit-loop conditions as still binding.

# 语义等效优先计划：PARAMETER 与 module/非 module 统一

> 制定日期：2026-09-11
> 分支：`module_unify`（基于 R18 `435bec23`，= `all_pass` tag，MYSTRAN 47.795s / 485 PASS）
> 优先级（用户明确）：**语义等效 > 正确性 > 性能**

---

## 一、背景与教训

### 1.1 本轮经过

起因是 R19 引入 MYSTRAN 性能回归（47.8s → ~49.5s），我在修复过程中**连续三次误判**：

| 尝试 | 假设 | 结果 | 证伪方式 |
|---|---|---|---|
| 按值分组改名 | "重复 static 对象造成布局扰动" | 49.5 → 54.4s ❌ | 真实 corpus |
| 取值处内联字面量 | "可变对象阻塞常量折叠" | 54.4 → 55.0s ❌ | `objdump`：gcc 本就折叠内部链接 static |
| 文件级 `constexpr` | "常量模型可减少指令" | 49.5 → 54.6s ❌ | 实测 `.text` 反增 4436 字节 |

全部 revert（`e96657df`）。

### 1.2 三条硬教训

1. **微基准对布局效应是盲的**。`perf stat` 显示指令数逐位相同（43.36G），但周期 +7%、IPC 4.29→4.01、L1i-miss +34%。**验收必须用真实 corpus + 交替测量**。
2. **构建间方差 ~1.6s**。同一份 R18 源码：14:35 构建 49.313s，18:11 构建 47.67s。**基线必须同源重建**，不能复用旧二进制。
3. **因果性不能从"差异文件数少"推断**。我曾因"R18→R19 只差 8 个文件"就归因 PARAMETER 改名，从未验证。

### 1.3 已验证的等价性（可放心依赖）

**汇编层面实测对照**（`gfortran -O2 -S` vs `g++ -O2 -S`）：

```
; SAVE / 局部变量（-fno-automatic）      ; PARAMETER
.local  k.0        |  .local _ZZ4cnt_E1k      gfortran: 取值内联立即数
.comm   k.0,4,4    |  .comm  _ZZ4cnt_E1k             取址落 .rodata
movl k.0(%rip),%eax|  movl _ZZ4cnt_E1k(%rip),%eax    deepf2c: static（可变）
```

- **SAVE：deepf2c 的 `static` 与 Fortran 逐条等价** ✅ → 不动
- **PARAMETER：deepf2c 是可变 static，gfortran 是只读常量** → 语义有差，需修

---

## 二、核心设计：PARAMETER 模型

### 2.1 Fortran 语义

PARAMETER 是**具名编译期常量**（F2018 19.3.1），**作用域 = 声明它的程序单元**，**无链接符号、无存储**。

### 2.2 目标模型（用户指定）

| 声明位置 | 目标形态 | 理由 |
|---|---|---|
| **module 内** | **文件级 `constexpr`** | module 是编译单元，其实体本就跨单元共享 |
| **非 module 程序单元** | **该单元内 `constexpr`** | 作用域就是那个子程序/函数 |
| 取值处 | 直接引用（编译器自行折叠） | 不做手工字面量内联 |
| ABI 取址处 | `f2c_arg(name)`（const_cast 适配） | 沿用现有助手，零新机制 |

### 2.3 关键收益：改名机制可删除

现状 `ParamScopePass` 之所以存在，是因为**所有 PARAMETER 都被抬到文件级**，同文件多单元同名会冲突，于是逐个改名（R19-F1）。

**新模型下不需要改名**：
- 非 module PARAMETER 各有自己的**函数作用域**，天然不冲突
- module PARAMETER 按 module 划分，不同 module 同名也不冲突

→ `ParamScopePass`（153 行）可删除，R19-F1 的正确性由**作用域**而非**改名**保证。

### 2.4 不做的事（已被证伪或有害）

| 不做 | 原因 |
|---|---|
| 手工在取值处内联字面量 | gcc 本就折叠；手工内联反而触发激进展开 |
| `f2c_arg(<字面量>)` | 造栈临时量（35 指令 vs 24） |
| 符号改名 | 布局位移主因之一 |
| 给 `constexpr` 加 `static` | 命名空间作用域 constexpr 已隐含内部链接 |
| 对数组/CHARACTER/COMPLEX/LOGICAL 用 constexpr | C++ 要求 literal type + 常量表达式，这些不满足 |

---

## 三、module/非 module 统一（调查结论）

独立 subagent 的全语法调查结论：

### 3.1 真正的重复实现（值得统一）

**`module_use_pass._scan_module_file:1095-1320`** —— 对**保持原生 Fortran 的 module**，重新 lex + 重新 parse 源文件、重新推导所有类型。与 HIR 侧 `_collect_module_vars:216-250` 是两套实现，靠手工对齐：
- 共享 `_var_visibility` / `derived_type_member_to_cpp_member`
- `_build_converted_module_exports:1398` 做形状桥接
- `module_type_snapshots.py` 做一致性同步

**风险**：改一套忘另一套 → 静默漂移。

### 3.2 有意的 ABI 分歧（不应统一）

module 的 PUBLIC 实体是**与原生 Fortran 的二进制接口**，必须字节兼容：

| 构造 | module 内 | module 外 |
|---|---|---|
| explicit-shape 数组 | `F2C_ABI_MODULE(mod,x)[N]` | `f2c::arr` |
| ALLOCATABLE 数组 | `f2c::fortran_array<T,N>` 描述符 | `f2c::arr` |
| 延迟长度 CHARACTER | `F2C_ABI_CHAR_LEN_SYM` | `f2c::fstring_dyn` |

**这是正确设计**，统一反而破坏 ABI。

### 3.3 共享权威（本是正确设计）

`external_module_var_info`（导入）与 `_own_module_var_ref`（宿主关联）回答不同问题，是**所有消费者的共享权威**。

---

## 四、附带发现的真 bug（有复现）

| # | 问题 | 位置 | 复现 |
|---|---|---|---|
| B1 | **NAMELIST 成员是 module 变量 → 生成不能编译的 C++** | `io_hir.py:366-390` 绕过 module 权威 | `error: 'nml_i' was not declared` |
| B2 | **从原生 module 读数组元素失败**（写可以） | `expr_type_resolution.py:256` 在回退前短路 | `error[H008]: untyped expression` |
| B3 | 跨单元用 module NAMELIST 组 → 成员列表为空 | `namelist_resolve_pass.py:32-43` 按单元建表 | 无 `.add` 调用 |

现有测试均为 program-scope，**三者皆未覆盖**。

---

## 五、执行计划

### 阶段 0：基线固化 ✅

- [x] 分支 `module_unify` @ R18 `435bec23`
- [x] 同源重建基线：**MYSTRAN 47.795s / 485 PASS**
- [x] 记录三条测量纪律（同源基线 / 交替测量 / 真实 corpus）

### 阶段 1：module 元数据双实现（**先做** — 唯一真源根因）

> 执行顺序：**5 → 5.5 → 1 → 2 → 3 → 4**。先固化锚点与测量纪律，再做正交的编译期优化（5.5），最后治根因（唯一真源），其余问题多半随之消解。

调查确认的**唯一真重复**：对保持原生 Fortran 的 module，
`module_use_pass._scan_module_file:1095-1320` **重新 lex + 重新 parse** 源文件并重新推导所有类型，
与 HIR 侧 `_collect_module_vars:216-250` / `TypeDeclPass` 平行。两者靠手工对齐：
- 共享 `_var_visibility` / `derived_type_member_to_cpp_member`
- `_build_converted_module_exports:1398` 做形状桥接
- `module_type_snapshots.py` 做一致性同步协议

**这是"改一套忘另一套 → 静默漂移"的温床，且已泄漏为 B1/B2/B3 三个实际缺陷。**

- [ ] **1.1** 测绘两条路径的职责边界与产出差异（哪些事实由谁推导）
- [ ] **1.2** 设计单一权威：module 声明只推导一次，原生/已转换共用一个数据形状
- [ ] **1.3** 红测试：固定两条路径当前的一致性契约（含已发现的漂移点）
- [ ] **1.4** 实现合并，删除重复扫描
- [ ] **1.5** 全量 e2e + 门禁 + 交替测量

### 阶段 2：PARAMETER 语义模型

> 铁律：先写红测试，再改 src，每步全量回归

- [ ] **2.1 红测试**：非 module 单元内 PARAMETER 应发射为**该单元内 constexpr**（当前是文件级 static）
- [ ] **2.2 红测试**：module PARAMETER 应发射为文件级 constexpr
- [ ] **2.3 红测试**：同文件多单元同名 PARAMETER，**不需改名**即可各自取值正确
- [ ] **2.4 实现**：`lower_to_cppir` 区分 module / 非 module 两种发射位置
- [ ] **2.5 实现**：ABI 取址走 `f2c_arg(name)`（const_cast）
- [ ] **2.6 删除** `ParamScopePass`（改名机制不再需要）
- [ ] **2.7 边界**：数组/CHARACTER/COMPLEX/LOGICAL 保持对象形式；`kind()` 等非常量初值保持对象
- [ ] **2.8 全量 e2e + 门禁 + 交替测量**

### 阶段 3：重新落地 R19 的正确性修复

R19 的 4 个正确性修复需在新结构下重新实现（不能直接 cherry-pick）：

- [ ] **3.1** F-1 同名 PARAMETER 作用域（由阶段 2 的结构天然保证）
- [ ] **3.2** F-2 内部 list-directed 写数组/COMPLEX（`a942775f`）
- [ ] **3.3** F-3 内部格式化写 L 描述符（`f5b63592`）
- [ ] **3.4** F-4 NAMELIST LOGICAL（`e62acc41`）

### 阶段 4：修复附带 bug

> 阶段 1 的合并预计消解其中多数；剩余的在此收口。

- [ ] **4.1** B1 NAMELIST module 成员（红测试已就位：`tests/e2e_single/namelist_module_member.f90`）
- [ ] **4.2** B2 原生 module 数组读
- [ ] **4.3** B3 跨单元 module NAMELIST

### 阶段 5：性能（最后处理）

- [ ] 以 R18 47.795s 为锚点，交替测量每个阶段的产物
- [ ] 若回归，用受控实验（逐个替换改动）定位，**不再猜测**
- [ ] 目标：≤ R18 水平

### 阶段 5.5：include 精细化控制 + PCH 接入构建链（执行序：5 之后、1 之前）

> 与阶段 1–4 **正交**、低风险、可独立验收。实测杠杆 ≈ **47% 构建时间**。
> 两条腿都要做：**裁剪 include**（治本、跨配置稳定）**＋ PCH 接入构建链**（覆盖剩余解析成本，且必须进依赖图防陈旧）。
>
> ⚠️ **属性：尽力而为（best-effort）**。用户决定"编译时间无所谓"，故本阶段**不是验收项、不是停止条件**。
> 达标与否都不阻塞后续；**唯一硬约束是不得引入正确性/性能回归**，若引入则按止损规则删回绿态（见 §八）。

**实测证据**（`-ftime-report`，MYSTRAN `build_mystran.09010217`）：

- `src/runtime/common.h:697-705` 无条件 include 运行时全部头 → 每个 TU 预处理展开 **166,977 行**
- 单 TU `parsing` 阶段 **~1.5s 且几乎恒定**（1.48–1.60s，**与 TU 大小无关**）→ 这就是纯头重解析成本
- 25 个真实 TU 样本：parse **36.9s / 总 77.7s = 47%**
- 200MB TU（`ALLOCATE_SPARSE_MAT`）：parse 3.09s / opt+generate 8.61s —— 后端 PCH 不覆盖，只能靠 5.5.1–5.5.2 或分块

**已证伪的担忧（不再作为风险）**：未使用的头内容**不影响运行性能**。GCC 源码 `ipa-inline.cc:2117-2131` 证明 TU 尺寸只累加"有 GIMPLE 函数体"的函数；实机 A/B：+4000 个未用 `inline` 函数使 TU 尺寸 12→12 不变、目标码逐字节相同。故本阶段**只压编译时间，不改代码生成**。

**（A）include 裁剪**

- [ ] **5.5.1** 测绘每个运行时头的真实使用率（初步：`namelist.h` 在 1965 个 MYSTRAN TU 中 **0** 使用；`write.h` 仅 502/1965）
- [ ] **5.5.2** 重头改为**按需 include**：`common.h` 只留最小公共集，使用方 TU 显式包含
- [ ] **5.5.3** 红测试：裁剪后 e2e 0 FAIL / 0 DIFF、门禁 4/4

**（B）PCH 接入 MYSTRAN 构建依赖链**（NASTRAN 已有 `_pch_rule_make`，MYSTRAN 目前是 no-op `_setup_pch_dir`）

- [ ] **5.5.4** MYSTRAN 走 **CMake**（非 NASTRAN 手写 Makefile），用 `target_precompile_headers(mystran PRIVATE runtime/common.h)`（CMake 3.28 ≥ 3.16，已确认可用）——PCH 自动进依赖图：**头改动 → .gch 重建 → 所有 TU 重编**，杜绝 GCC 静默用陈旧 `.gch`
- [ ] **5.5.5 逐位一致是硬约束**（否则 GCC **静默忽略** PCH，白建）：
  - **宏状态**：1965 个 TU 都在 `#include "runtime/common.h"`**之前**定义 `F2C_COMPILER_GFORTRAN` / `F2C_ABI_GFORTRAN` / `F2C_FC_GFORTRAN`（空值；唯一例外 `common_blocks.cpp` 不 include 任何头、不需 PCH）。故须全局 `add_compile_definitions(F2C_COMPILER_GFORTRAN= F2C_ABI_GFORTRAN= F2C_FC_GFORTRAN=)`，使 PCH 与 TU 状态同构（同 NASTRAN `PCHFLAGS` 手法）
  - **编译选项**：`target_precompile_headers` 对 PCH 与 TU 复用同一 target flags，天然规避 NASTRAN 踩过的 `-fPIC`/`-fpie` 不匹配陷阱；仍须验证 `F2C_*` 宏之外无其他前置宏
  - **多配置**：i4/i8 的 `f2c_integer` 宽度不同 → **每配置各一份 PCH**（CMake 按 target/配置天然分目录）
- [ ] **5.5.6** 红测试：全量 e2e 0 FAIL / 0 DIFF、门禁 4/4（MYSTRAN + NASTRAN）
- [ ] **5.5.7** 实测：同源重建 MYSTRAN/NASTRAN 构建时间 A/B（目标 ≥25% 降幅）；运行性能不回归（交替测量，确认 PCH 未改代码生成）
- [ ] **5.5.8** NASTRAN 侧核对：既有 `_pch_rule_make` 保持，仅确认其 `RUNTIME_HEADERS` 依赖覆盖 5.5.2 裁剪后的头集合

> **为何两条腿都要**：裁剪治本、不依赖 flag 匹配、跨 i4/i8 稳定；PCH 覆盖裁剪后剩余的解析成本（模板实例化不入 PCH 缓存，故裁剪 + PCH 互补，非替代）。

---

## 五之二、审计循环的恢复条件

审计循环（#30）**暂缓**，直到：
1. 阶段 1–5.5 全部完成
2. **验收标准三项全部达标**（语义等效 / 正确性 / 性能）
3. 门禁 `regression_test.sh` ALL TESTS PASSED (4/4)

达标后**重新激活**独立 subagent 全项目审计 → 修复 → 回归 → 再审计，**无限循环直到 CLEAN（无轮数上限，用户指定）**。
"每轮必须全项目独立审计，不得局限于上轮修改面"（用户既定纪律，见记忆 `audit-full-project-not-diff-scoped`）。

> ⚠️ **违规记录（2026-09-11）**：主 agent 在阶段 1–5.5 未完成、验收未达标的情况下，
> **擅自启动了审计循环**（生成 N-1…N-8 一批"round-16"标签的发现并逐个修复）。
> 用户纠正：**计划顺序是 5 → 5.5 → 1 → 2 → 3 → 4；审计循环暂缓**，不得抢先。
> 处理：立即停止审计 subagent；审计循环**重新挂起**，回到计划执行序。
> 注：该批修复本身经红测试验证、非回归（见下"搭车修复"），保留；但**流程违规**，
> 后续一律按计划推进，不再自行插入审计轮次。

### 搭车修复（审计偏离期间产出，已验证非回归，保留）

以下缺陷系审计偏离期间修复，均有红测试、e2e 0 FAIL/0 DIFF、门禁 4/4，**不属于**审计循环恢复；仅记录留痕：

- N-5：USE 导入的 module PARAMETER 未在 HIR 构造期折叠 → DATA 重复数塌缩 / 显式形状 extent 变裸名（`4af20b71`）。
- N-6 / round-14 F4：`DeclResolutionPass` 绕过快照权威、只刷 `module_vars` 不刷 `external_module_use`（`b777d21b`）。
- N-7：generic/operator 参数类型匹配双实现合并（`d74b7e24`）。
- N-8：Hollerith/CASE 体遍历用短元组、漏 SELECT CASE（进行中）。



---

## 六、验收标准

| 项 | 标准 |
|---|---|
| 语义等效 | PARAMETER 取值/取址在汇编层面与 gfortran 同构 |
| 正确性 | 全量 e2e 0 FAIL / 0 DIFF；MYSTRAN 485 PASS |
| 性能 | MYSTRAN ≤ R18 锚点，交替测量确认（**硬线，不得回退**） |
| 编译时间 | **非验收项**（用户：无所谓）。阶段 5.5 尽力而为，达标与否不阻塞 |
| 门禁 | `regression_test.sh` ALL TESTS PASSED (4/4) |
| 纪律 | 每步：红测试 → 改 src → 全量回归 → 提交 |

---

## 七、遗留事项

- **#46** harness 缓存漏洞（缓存可跳过真实构建）——**已纳入"一律修复"范围**（测试基建可改，但须带红测试自证 + 门禁 4/4）
- 阶段 5 的 module 元数据合并——大工程，需独立评估
- **`--fno-automatic` / SAVE 存储线**：建议**不并入本计划**（改代码生成、风险高、收益未证），仅记录。除非用户驳回。

---

## 八、无人值守运行契约（用户决策记录，2026-09-11）

> 本节是无人值守期间的**授权边界与停止规则**，优先级高于本文件其余叙述。

### 8.1 Git 授权

- 仅在本分支 `module_unify` 上作业；**绝不重写 `all_pass`（435bec23）及更早的共享历史**。
- 每步纪律：红测试 → 改 `src` → 全量回归 → 提交（本地 commit，**不 push**，用户未授权）。
- **可 rebase / reset 掉 `all_pass` 之后的提交**（即本轮自己的工作量）。
- 失败收场**优先直接删除 commit**，而非 `git revert`；仅当"该失败有留存价值"时才用 revert 保留记录。

### 8.2 验收硬线（只有这两条）

1. **正确性**：全量 e2e **0 FAIL / 0 DIFF**；MYSTRAN 485 PASS；门禁 `regression_test.sh` **4/4**；NASTRAN benchmark 129 PASS / 0 FAIL。
2. **性能**：MYSTRAN ≤ R18 锚点（交替测量）。

编译时间为**非验收项**。语义等效为设计目标（阶段 2 的判据），不单列停止线。

### 8.3 止损规则

- 出现 FAIL/DIFF：**先修**；同一问题连续 **3 次**尝试仍不成功 → **删除本轮 commit 回绿态**，继续后续阶段，报告标注。
- 性能回退：受控实验（逐个替换改动）定位，**不再猜测**；定位不了 → 删回绿态并记录。

### 8.4 修复范围

- **一律修复**：任何有最小复现的缺陷（含计划外），**含测试/构建基建**（harness、`regression_test.sh`、`build_*.py`）——但须带红测试自证 + 门禁 4/4。
- **永不触碰**：`tests/blacklist.json`（用户禁区）、`gap_*.f`（已知不支持，勿修）。
- 无红测试不做修复（铁律）；不给具体变量名/路径/标识符做特判（无硬编码）。

### 8.5 停止 / 汇报

- 仅当"需要用户决策且无法用默认值推进"或"回到绿态后仍无法继续"时**全局停下**并汇报。
- 汇报节奏：**每完成一个阶段推一次** PushNotification；卡住需拍板时立即推。
- 审计循环终止：**无限直到 CLEAN**。
