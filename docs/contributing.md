# 贡献指南

> 目标读者：要动 `src/`、要加测试、要加语料的人（含 AI agent）。
> 动手前先读 [`../AGENTS.md`](../AGENTS.md)（项目行为准则）与
> [`architecture/invariants.md`](architecture/invariants.md)。

---

## 1. 从哪开始

**先问自己是哪一层的事**：

| 我要改…… | 层 | 红线 |
|---|---|---|
| `.f` 的解析结果不对 | 编译器内核（`src/lexer`/`src/parser`/`src/hir`） | 见 §2 流程 |
| 生成的 C++ 语义不对 | `src/passes/` / `src/lowering/` / `src/cpp_ir/` | 见 §2、§3 |
| 一个语料上跑挂了 | EDD（`scripts_v2/`） | **不改 `src/`**，见 [`edd.md`](edd.md) |
| 一个 bug 要永久修 | TDD（`tests/` → `src/`） | 先有失败 case，见 [`tdd.md`](tdd.md) |
| 加一个新语料 | PDD（`ALCorpora/`） | 见 §4 |

---

## 2. 改 `src/` 的唯一合法路径（TDD）

复述 [`tdd.md`](tdd.md) §1 的硬性要求 —— 这是本项目**最重要的一条纪律**：

1. 在**真实使用**里找到失败（build error / DIFF / crash）；
2. 在 `tests/` 下隔离一个**最小复现**，且当前 alforce 在它上面 FAIL、Fortran 能正确跑；
3. **单独提交**这个失败 case（`git commit -m "gap: <描述>"`）；
4. **然后**才改 `src/`，改动只限于让新 case PASS；
5. **全量回归** `python3 scripts_v2/test.py run` → 0 FAIL、0 新 DIFF；
6. **fix 单独提交**。

**理由**：每个修复因此是通用、可验证、防回归的。没有已提交的测试，"修复"就是猜测。

---

## 3. 加一个 pass

**前置**：已有一个失败 case（§2）。

1. 在 `src/passes/<name>.py` 里放**恰好一个** pass 类（单职责，`AGENTS.md` #1）。
2. 声明元数据（见 [`architecture/pass-context.md`](architecture/pass-context.md)）：
   ```python
   class MyPass(Pass):
       name = "my-pass"
       requires: Set[str] = {"semantic_builder", "abi_target"}   # 读的 ctx 字段
       produces: Set[str] = {"solved_program"}                   # 写的 ctx 字段(含就地修改)
   ```
   **`produces` 要写全**：赋值 (`ctx.X = …`) 与就地修改 (`ctx.X[k] = v`) 都算写。
3. 在 `src/passes/pipeline_def.py` 的**对应 Phase** 列表（`_PHASE1_PASS_CLASSES` 或 `_PHASE2_PASS_CLASSES`）里**只加一次**
   （`"SINGLE SOURCE OF TRUTH"`）。**放对 Phase**：
   - 消费原始 `parse_result` / `SourceProgram`、做作用域/声明/关联/隐式/引用收集的 → Phase 1（且只有 `ast-to-hir` 读 `parse_result`）；
   - 语义求解、规划、密封（`SemanticSealPass`）、密封后校验（`BoundValidationPass`）、降级（`BoundLoweringPass`）与发射（`EmitPass`）→ Phase 2。
4. **顺序约束**：如果你的 pass 的答案被另一个 pass 用来"决定它自己怎么跑"，
   你要排在**它之前**（见 [`architecture/pipeline.md`](architecture/pipeline.md)）。跑 `_validate_deps` 会帮你发现
   "有孤儿 require 或 producer 在后"。
5. **单一权威**：先问"这个事实是不是已经被 `ctx.semantic_builder` / `ctx.bound_program` 或某个 `ctx.*`
   回答了"。共享契约放进 `src/hir/`（如 `semantic_values.py` / `semantic_plans.py`），
   **别在 pass 里各写一份**。
6. 跑守门测试：
   ```bash
   python3 -m pytest tests/unit/test_pass_dependencies.py tests/unit/test_pass_diagnostics.py -q
   ```
7. 全量回归。

**别做的**：拼 C++ 字符串、直接构造 CppIR 节点（那是 lowering 的事）、
硬编码 `f2c::xxx`（走 `src/intrinsics.py`）。

---

## 4. 加一个语料

**大方向**（PDD 层，见 [`protocol.md`](protocol.md)）：语料由 `ALCorpora/` 的
`admit.py` / `bench.py` 规范化 —— 先**真跑一遍**，再抽两份协议。

完整流程：

1. **让 `ALCorpora` 拉取/承认项目**（走 `admit.main`：取编号 → fetch → native 构建 →
   §A 证明 → §B 验证 → `record_row`）。一步失败会打开一个 **seam**，由 agent 回答
   （`native_commands` / `prepare_ops` / `facts` / `declaration` / `protocol_gap`）。
2. 语料落到 `ALCorpora/benchmark/<NNN>-<name>/`（检出 + `protocol.json` +
   `verification_plan.json`）。
3. **在主仓接上部署事实**：写一个 `f2c_<corpus>.json`
   （键见 [`edd.md`](edd.md) §8）。**必须**含 `runtime_include`（指向仓库 `src/`）、
   `policy_flags`（至少 `-falign-functions=64`）、`tree_root`、`protocol`、
   `target_dir`、`binary_name`/`driver_pair`。
4. **验证被 gate 自动发现**：`discover_configs` 会找到任何带 `tree_root` 的
   `f2c_*.json` —— 新 config 存在即被 gate（`regression_test.sh` TEST 3+）。
5. 跑一次 `python3 scripts_v2/edd_loop.py allcpp --mode release -c f2c_<corpus>.json`。

**红线**：

- **语料名不许进 `src/` / `scripts_v2/` 的通用逻辑**（`AGENTS.md` §8 无硬编码特例）。
  LAPACK 的 precision label 曾被写进 suite 表读器，后被移除（`b0d45010`）。
- 语料 config 里**不许**写机器相关绝对路径（`be59bde7` 已把这类清掉）；
  协议与验证计划**不进 git**（机器相关，含捕获机路径）。
- 语料自己的 `benchmark/<NNN>/` 目录是**数据**，不改它的源（`AGENTS.md` §10 step 4）。

---

## 5. 提交纪律

**分层的提交**（EDD/TDD 流程，见 [`tdd.md`](tdd.md) §4）：

| 前缀 | 只含 | 例子 |
|---|---|---|
| `gap:` | 仅 `tests/gap_{stem}*` 文件 | `gap: <stem> — <reason>` |
| `fix:` | 仅 `src/` 文件 | `fix: <stem> — <reason>` |
| `refactor:` | 仅 `src/` | |
| `feat:` | 新机制 | |
| `upd:` | 更新 | |

**一次提交一层**：绝不把测试 case 与 `src/` 修复混在一个 commit。

**所有 git commit 消息必须英文**（subject 与 body 都不得含中文，`AGENTS.md` §11）。
理由：历史一致性/跨语言协作、避免编码渲染问题、便于 grep。
本会话约定：消息结尾加 `Co-Authored-By: Claude Code <noreply@anthropic.com>`。

**绝不提交**（gitignore 或纪律）：

- `f2c_state.json`（系统状态，只 `edd_loop.py` 写）；
- 生成码（`cpp_candidates/*.cpp`、`.f2c_output/`）；
- `tests/blacklist.json`（用户独控）；
- `docs/`（本手册，用户要求不提交）。

**只在被要求时提交**（本会话用户规则）。

---

## 6. 代码风格 / 双语约定

`AGENTS.md` "Bilingual Convention"：

| 内容 | 语言 |
|---|---|
| Python / C++ 注释 | **英文** |
| 问题描述 / 规格文档 | 中文 |
| Git commit | **英文** |
| 测试 `.f`/`.f90` | Fortran |
| 运行时函数名 | `f2c::xxx`（namespace 里不要冗余 `f2c_`/`fortran_` 前缀） |

lint/type 工具（`pyproject.toml`）：ruff（E4/E7/E9/F，忽略 E501/F401）、mypy、
vulture（`src`，置信度 ≥80）、bandit（排除 tests/benchmarks/build_*）、import-linter。

**注释的用途**：本项目大量注释在**记录为什么**（一次事故、一个顺序约束、一个不变量）。
—— 写修复时**照这个风格**留注释，别只留"做了什么"。

---

## 7. 改动任何东西后的固定动作

```bash
# 1. 编译/回归(必要时先单测)
python3 -m pytest tests/unit -q
python3 scripts_v2/test.py run
# 2. 改了 src/ → 要重转 + 重 gate(至少目标语料)
python3 scripts_v2/edd_loop.py allcpp --mode release -c f2c_lapack.json
```

**永远不要**批量改多个 pass 再看总结果 —— `AGENTS.md` §6：
"After every code modification, verify it compiles and runs correctly before moving to the next task."

---

## 8. 一个"根因"提交前的自查（§5）

在按下 commit 之前，对修复问这三个问题：

1. **枚举**所有能满足当前失败 case 的根因假设。
2. 若多于一个存活 → 加一个**区分性测试**把它们分开，
   或挑出"从**语义权威**派生"的那个，并明确点出其余是**代理**。
3. 若权威修复比代理修复大 —— **这不是推迟它的理由**（代理就是换名的症状修复）。

worked example（`AGENTS.md` §5 a42a8）：F2C_COMMON 成员序的 bug 用
"按 merged layout 重排"修好了 —— 那是**代理**；权威是**单元自己的 COMMON 语句**（HIR）。
下一个变体（类型声明在 COMMON 之前）又崩。这个例子值得在每次提交前默念一遍。
