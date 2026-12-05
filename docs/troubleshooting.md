# 排错

> 常见失败模式与**真实案例**（带 commit 或 `file:line`）。
> 前半是"按症状查"，后半是"按层查"。

---

## A. 按症状查

### 生成码能过、C++ 编译报 `too many arguments`

**原因（已修的两次同类）**：ABI 槽位数算少。
`CallArgCountPass` 必须在 `CallABIClassifierPass` **之后** ——
后者把隐藏的 CHARACTER 长度槽写在 `HirCallArg` 上，前者数的就是它。
顺序反了 → callee 少垫一个槽 → call site 报 'too many arguments'
（`src/passes/pipeline_def.py:144-151`）。
`ForwardDeclPass` 同理（`:152-159`）。

### 一个"定义了但从不调用"的语句函数生成出 `redefinition of and_`

**原因**：`StatementFunctionPass` 必须在 `ImplicitResolverPass` **之前**
（`src/passes/pipeline_def.py:99-108`）。顺序反了，
`ImplicitResolver` 问不出"这个名字是不是本单元定义的语句函数"，
于是一个定义了却没 CALL 的语句函数既被当变量铸了 `f2c_i4 and_ = {0};`，
又被 emitter 生成了 `auto and_ = [&](...)` lambda。

### 一个 phase-2+ pass 突然崩在 `NoneType`

**原因**：Phase 1 之后原始 dict AST 被**销毁**了（`purge_ast_after_n_passes = 8`）。
任何 Phase 2+ 的 pass 读 `input_data` 都会拿到 `None`。**这是设计如此，不是 bug。**
修法是把这个 pass 迁到读 `ctx.bound_program`（或 `ctx.semantic_builder`），**不是**恢复 AST
（见 [`architecture/invariants.md`](architecture/invariants.md) §1）。
守门测试 `tests/unit/test_pass_diagnostics.py::test_only_ast_to_hir_reads_input_data`。

### 全量回归报"unmet dependency" / `E060`

**原因**：某 pass 的 `requires` 字段没有（或没有**更早的**）producer。
用 `--pass-filter` 跑时只是 `[WARN]`（LLVM `opt` 风格），生产路径是**硬失败**。
修法：要么给产它的 pass 提前，要么补 `produces`（见
[`architecture/pass-context.md`](architecture/pass-context.md) §5）。

### 单测 `test_requires_covers_ctx_reads` 失败

**原因**：某 pass 读了 `ctx.X` / `ctx_pass.X` / `self._ctx.X` 但没在 `requires` 声明。
历史案例：旧管线中 `module_rename_map` 曾漏进 `expr_type_resolution`（对应现行 `semantic_solve` 阶段）。
（`tests/unit/test_pass_dependencies.py:52-56`）。
修法：把字段加进 `requires`（或若它是配置字段，加进白名单）。

### gate 判 DIFF，但单个 case 手跑是好的

三个高频原因：

1. **两个 gate 并发** → 共享机器，时序敏感基准**伪造 DIFF**。**绝不并发。**
2. **`-fno-automatic` 陷阱**：一个需要 `-fno-automatic`
   （或相反）的 gap 测试没打 `C NEEDS_FNO_AUTOMATIC` 标记 → **假 DIFF**
   （`f2c-error-to-test/SKILL.md:46-99`）。这是最常见的假 DIFF 来源。
3. **布局漂移**：instructions 平（<2%）但 cycles 涨 >10%、
   `stalled-cycles-frontend` 涨几倍 → 怀疑**代码布局**，不是被测改动
   （见 [`performance.md`](performance.md) §3）。

### gate 报 `Error in DLAEXC: RMAX = 0.450D+16` 却"ctest 全过"

**原因**：LAPACK 的判官**不是** ctest 的 "215/215 passed"。
一个打印数值错误的 driver **照样 exit 0**。判官是 driver 表里的
`numerr`/`otherr`（`regression_test.sh:13-28`）。别拿 ctest 出口码当判词。

### 某个 stem 一直 `BUILD_FAIL`，但它明明该转换

- 检查它是不是 **MODULE 生产者**：生产者只有在**全部**消费者 PASS 后才可选
  （`edd/decision.py:105-144`、`scripts_v2/edd/dependency.py:50-68`）。
- 检查 `F2C_FAIL`：**永不被循环自动重试**（`decision._eligible_key`，`:13-30`）；
  要重试得先 `--retry`（把非 PASS 重置为 TODO）。

### `f2c_state.json` 看起来坏了 / 处理错文件

**绝不手工编辑**（`AGENTS.md` §6）。唯一合法修法：删掉它，让
`edd_loop.py --reset` 从头重建。

### 重建归档得到的是纯 Fortran 二进制（不是全 C++）

**原因**：`--cpp-candidates` 单独用不生效 —— `generic_builder.main()` 走了纯 Fortran 路径，
**无声**产出看似合理的纯 Fortran 二进制。**必须**与 `--f2c-state` 同用，
且生成树要是**子目录布局**（不是平的），否则每个 stem 记 "*.cpp not found" 并回退。
**验证用大小**（~21MB C++ vs ~6MB Fortran）与 `nm -C | grep -c 'f2c::'`，
不是"它构建了"（`AGENTS.md`；见 [`performance.md`](performance.md) §5）。

### `tests/cache` 里的 Fortran 输出导致**假 DIFF**

缓存陈旧 → 之前通过的测试报假 DIFF。修法：`python3 scripts_v2/test.py run <name>`
重跑该 case（[`../docs/reference/pitfalls.md`](reference/pitfalls.md)）。

### BLAS 相关：23 个 MYSTRAN case DIFF

**不是 matmul 写错了**（`cblas_dgemm` 与 gfortran 的 MATMUL 1.9e-16 内一致）。
是 **FMA**（`OPENBLAS_CORETYPE=PRESCOTT`(SSE2) → PASS，`HASWELL`(FMA) → FAIL），
而 threaded OpenBLAS 又比便携内核**慢 6.8×**。
**三个语料的 config 都声明 `-DF2C_NO_BLAS`**，走便携 ikf 内核。
**别把外部 BLAS 放到语料的链接行上**（`AGENTS.md` "MATMUL"）。

---

## B. 按层查：三个"看起来对但错"的历史根因

这三条不是 bug 列表，是**思维陷阱**，值得每次提交前对照。

### B1. proxy fix —— 空输出相等是**假通过**

一个 case 的两侧都输出空 → diff 相等 → 判 PASS，但**什么都没验证**。
（memory: *empty-output-equality-is-a-false-pass*。）同理，
`references`/比较器的 `require_min` 缺失会让"没跑成的运行"读作干净 ——
所以**没有 `require_min` 的 plan 会被拒**（`AGENTS.md`；见 [`protocol.md`](protocol.md) §5.2）。

### B2. 提前返回下游的守卫是**死码**

（memory: *a-guard-below-an-early-return-is-dead*。）
"计数守卫看不到复用的路径" —— 用一个计数/形状谓词当安全检查时，
它可能对某个复用路径完全无效。

### B3. 名字键的作用域表**跨文件碰撞**

（memory: *name-keyed-scope-tables-collide-across-files*；`AGENTS.md` §8。）
一个只按**名字**索引的作用域结构，会在两个文件定义同名单元时相撞
（BLAS TESTING 的 `sblat2.f`/`sblat3.f` 都有 `SCHK1`）。
`ctx.format_labels` 的键是 **(file_id, unit_name)**，不是 name
（`src/passes/infrastructure.py:226-234` 的注释专门讲了这段）。
**修法是加键（file, unit），不是加特判。**

---

## C. 协议层失败

### `${TREE}` 错一层 → 3489 个生成源重定根到不存在的位置

**不是抽取器错** —— `infer_tree_root` 的推断是对的；
错在**调用方** `--tree-root` 多/少一层（外源构建下指到源码 checkout 而非 `build/`）。
**skill 不要覆盖 `--tree-root`**；
`capture.tree` 记录**观察到的**构建树，部署侧 `origin_instance` 必须**等于**它
（layer3 设计 §5.2，`docs/project/layer3-protocol-design.md`）。

### 链接行里的对象操作数换语言后失效

link 命令里的对象是**捕获期拼写**（`isamax.f.o`）；单元换 C++ 后应变成 `isamax.cpp.o`。
所以协议把它抽象成 **`@{objects}`**，重放期按**选中集**展开
（`alcorpora/flat_cmake.py:645-729`，见 [`protocol.md`](protocol.md) §4）。
若你看到一份协议里链接命令**写死了** `.f.o`，那是没走 `_abstract_objects`。

### `capture` 段总是 `{}`

所有已提交协议里 `capture` 都是空的，因为 `extract_and_prove`
（`admit`/`fetch` 路径）只调 `_read`、从**不设** `capture`
（`alcorpora/onboard/extract.py:1621-1625` vs `:1776-1796`）。
**待确认**这是 bug 还是有意（见 [`protocol.md`](protocol.md) §10）。

---

## D. 环境 / 工具的坑

| 症状 | 原因 | 修法 |
|---|---|---|
| PyPy3 `SyntaxError: str \| None` | PyPy3 = Python 3.9 | `from __future__ import annotations` |
| PyPy3 嵌套 f-string 引号报错 | | 提取到临时变量 |
| `pgrep` 自匹配（等循环里） | pattern 匹配到自己 | 排除自身 pid（memory: *pgrep-self-match-in-wait-loops*） |
| 跨构建树字节不同 | 时间戳/路径嵌入 | 用 digest 比**内容**，不是比字节（memory: *byte-identity-across-build-trees-is-impossible*） |

---

## E. 一条元规则

**"不能失败的检查不是检查"**（memory: *a-check-that-cannot-fail-is-not-a-check*）。
写完一个守卫后，先**故意让它失败一次**（注入一个违反），确认它真的会红。
同理，**记录过的测量会过期**（*a-recorded-measurement-answers-for-the-shape-it-measured*）：
一个"否证"只在它测过的那个形状上成立。

更多真实案例见 [`../docs/reference/pitfalls.md`](reference/pitfalls.md)；
性能类见 [`performance.md`](performance.md) §7。
