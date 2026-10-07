# 参考 — 术语表

> 本项目自造词与跨层缩写。按字母/拼音排序；来自代码的位置带 `file:line`。

---

## 三层与流程

| 术语 | 含义 | 出处 |
|---|---|---|
| **PDD**（Project-Driven Development） | 层 1。拉真实项目、抽两份协议。在 `ALCorpora/` | `AGENTS.md` "three layers" |
| **EDD**（Error-Driven Development） | 层 2。在真实项目上跑转换、把 error 隔离成最小复现。在 `scripts_v2/` | 同上 |
| **TDD**（Test-Driven Development） | 层 3。按 case 驱动 `src/` 开发。在 `tests/` → `src/` | 同上 |
| **stem** | 一个**翻译单元**，键为 `<subdir>/<filename>.<ext>`（相对语料源根）；**扩展名无关**（`a.f` 与 `a.cpp` 是同一 stem） | `ALCorpora/alcorpora/private_protocol.py:88-100` |
| **tail key** | stem 的比较键：basename、去扩展名、小写（状态表与协议从不同根量出，用尾键对齐） | `scripts_v2/edd/flip.py:41-48` |
| **gap 测试** | 一个最小复现：当前 alforce 会 FAIL、Fortran 能正确跑 | `AGENTS.md` §10 |
| **鉴别性变体**（discriminating variant） | agent 修复时**新增**的测试文件，防止"代理修复"通过 | [`../tdd.md`](../tdd.md) §4 |
| **代理修复**（proxy fix） | 让当前 case 通过、但不在语义权威处的修复；下一个变体会崩 | `AGENTS.md` §5 |

---

## 编译器内核

| 术语 | 含义 | 出处 |
|---|---|---|
| **HIR** | Typed High-level IR，Fortran 语义被显式化 | `src/hir/` |
| **CppIR** | C++ 语义的 typed 节点树 | `src/cpp_ir/` |
| **Pass** | 单一职责的转换/分析单元 | `src/passes/infrastructure.py:394` |
| **PassContext** | 所有 pass 共享的状态（LLVM AnalysisManager 角色） | `:161` |
| **PassResult** | `ok` / `output` / `diagnostics` | `:123` |
| **requires / produces** | pass 读/写的 ctx 字段声明（就地修改也算写） | `:416-417` |
| **AST purge** | Phase 1 之后销毁原始 dict AST（`purge_ast_after_n_passes=8`） | `src/passes/pipeline_def.py:88` |
| **H007 / H008** | pre-lowering gate：每个变量引用可解析 / 每个表达式有 `cpp_type` | `src/passes/hir_validation.py:37-67` |
| **AbiTarget** | 名字修饰/类型映射的单一权威 | `src/abi/target.py:378` |
| **`safe_ident`** | C++ 关键字 / C 库全局名冲突时加 `_` | `:497-506` |

---

## 协议层（PDD）

| 术语 | 含义 | 出处 |
|---|---|---|
| **构建协议** `protocol.json` | compile database 的**超集**（对象形状，非数组） | `alcorpora/private_protocol.py` |
| **验证协议** `verification_plan.json` | "怎么知道一次运行是对的？" | `alcorpora/verification_plan.py` |
| **`${TREE}`** | 重放必须**造**的东西；绝对路径 = 只**读** | `alcorpora/tree_anchor.py:21` |
| **`@{objects}`** | 链接行的成员对象占位符；重放期按**选中集**展开（换语言后贡献新对象名） | `alcorpora/flat_cmake.py:645` |
| **product** | 协议里的产物：`kind ∈ {archive, exe}`，`stems` 是唯一成员字段 | `private_protocol.py:217-269` |
| **`prepare`** | 幂等的一次性准备 op `{op, check, run}`（check 成立则跳过） | `private_protocol.py:429` |
| **`own_roots`** | 语料自有源根（区分 vendored 第三方） | `private_protocol.py:377` |
| **target.kind** | 验证计划的产物形态：`product`（一个 exe）或 `tree`（库 + 多个 driver） | `verification_plan.py:86-122` |
| **§A / §B** | A = 重放**构建**协议来自证；B = **运行**验证协议 | `alcorpora/onboard/selfcheck.py`、`verify/suite.py` |
| **自证**（self-verifying） | driver 自己打印判词表（LAPACK）；`golden.source: none` + stamp | `verification_plan.py:173-187` |
| **seam**（接缝） | admit 某步失败时打开的类型化提问，由 agent 回答 | `alcorpora/seams.py:45-46` |
| **`require_min` / `require_zero`** | 非空洞性声明；**没有 `require_min` 的 plan 被拒** | `verification_plan.py:382-401` |
| **`admit`** | 入库一个语料（取编号 → fetch → native → §A → §B → 记录） | `ALCorpora/admit.py:674` |

---

## EDD / TDD

| 术语 | 含义 | 出处 |
|---|---|---|
| **flip** | 把 `(protocol, state)` 变成单一形态协议：这次构建取 `.f` 还是 `.cpp` | `scripts_v2/edd/flip.py` |
| **`CONVERTED_STATES`** | `('PASS','WIP')` —— "这个单元已转换"的唯一定义 | `flip.py:26` |
| **`f2c_state.json`** | 系统状态（stem → 状态）；**只 `edd_loop.py` 能写** | `scripts_v2/edd/state.py` |
| **StemState** | `PASS/WIP/TODO/BUILD_FAIL/DIFF/TIMEOUT/SLOW/CRASHED/F2C_FAIL` | `state.py:15-26` |
| **`allcpp`** | 所有 stem 视为 PASS，整树当 C++ 构建+基准 —— **接受门禁用它** | `edd_loop.py:48-57` |
| **baseline** | 无 WIP 时的构建（`is_baseline()`）；否则是单 stem 迭代 | `scripts_v2/edd/context.py:91-92` |
| **false-clean 守卫** | 一个批"绿"必须证明它真以 `.cpp` 编译（对象存在 + 不旧），否则 ABORT | `generic_builder._stem_compiled_as_cpp` |
| **`todo_v2.yml`** | 失败的 case 表；status 就是它所在的 YAML 段（open/done/skip） | `scripts_v2/edd/todo_v2.py:87-100` |
| **git guard** | TDD 期间：agent 不许 commit、不许弱化已有测试、必须有 src/ 改动 | `scripts_v2/edd/tdd.py:43-65` |
| **report 契约** | agent 交回的 `tdd_log/<id>_report.json`（conclusion/root_cause/files_changed/verification） | `scripts_v2/edd/report.py:109-195` |

---

## 性能 / 归档

| 术语 | 含义 | 出处 |
|---|---|---|
| **all_pass** | 滚动 tag：永远指向最新通过完整 gate 的 commit；接受线 = `current/all_pass <= 1.02` | `AGENTS.md` "Efficiency Criterion" |
| **policy_flags** | 语料 config 里每个转换单元额外拿的 flag（含 `-falign-functions=64`、`-DF2C_NO_BLAS`）；排在强制 flag **之前** | `scripts_v2/protocol_variant.py:327-332` |
| **`DEFAULT_MODE_FLAGS`** | 语料没声明时的默认 flags | `scripts_v2/edd/generic_builder.py:57-61` |
| **A/B（ABAB）** | 同会话交替测量、每对翻转顺序；**绝不**先后跑 | `scripts_v2/test_perf.py:97-130` |
| **`-falign-functions=64`** | 固定构建策略（热函数相位效应：同机器码、不同地址 → cycles +31.5%） | `tests/perf/repro_code_alignment/` |
| **归档** | `benchmarks/history/<stamp>_<rev>/` 捕获一次运行的全部（内容寻址） | `scripts_v2/archive_state.py` |
| **`cpp_candidates`** | 生成的 C++ 树；（与 `src/` 一起）足以做一次全 C++ 重建 | 同上 |
| **blame the layout** | instructions 平但 cycles 涨 → 怀疑函数对齐相位，不是被测改动 | `docs/reference/pitfalls.md` |

---

## 其它

| 术语 | 含义 |
|---|---|
| **`-DF2C_NO_BLAS`** | 运行时开关：定义则为真 → 走便携 matmul 内核（三语料都定义） |
| **`fixed` / `free` format** | `.f/.f77` 固定格式（72 列）；`.f90+` 自由格式 |
| **blacklist** | `tests/blacklist.json`，已知失败分类，**用户独控，永不修改** |
| **BF / `f2c_*.json`** | 主仓把协议接上本机的**部署** config（`tree_root`/`target_dir`/`policy_flags`…） |
| **deploy fact**（部署事实） | 随机器的东西（用哪棵树、产物落哪、setup 脚本、runtime include）；与"随语料走的协议"相对 |
