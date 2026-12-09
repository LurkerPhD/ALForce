# TDD 层 — 按 case 驱动 `src/`

> TDD = **Test-Driven Development**。它是**唯一被授权修改 `src/` 的层**。
> 每个改动都必须由一个**已提交的、当前会 FAIL 的**测试用例驱动
> （`AGENTS.md` §10 硬性要求）。
> 引擎在 `scripts_v2/tdd_loop.py` + `scripts_v2/edd/tdd.py` 等。

---

## 1. 铁律：没有失败的 case，不许改 `src/`

`AGENTS.md` §10 "No Change Without a Failing Test Case"：

改 `src/` 之前**必须**：

1. **在真实使用中找到失败** —— 一个真实项目（如 NASTRAN-95 增量转换）的
   build error / runtime crash / DIFF；
2. **在 `tests/` 下隔离一个最小复现**，且**同时**满足：
   - ✅ Fortran 版本用 gfortran/ifort 能正确构建、运行、无错退出；
   - ✅ 用 stdout/屏幕输出**证明**功能对错；
   - ✅ **当前 alforce 在转换/构建/运行/DIFF 上失败**；
   - ✅ 可以是单 `.f`，也可以是多文件目录；
3. **单独提交这个失败的 case** —— `git add tests/<name>.* && git commit -m "gap: <描述>"`；
4. **然后才改 `src/`** —— 改动**只限于**让新 case PASS；提交前跑一遍 §5 的语义权威检查；
5. **全量回归** —— `python3 scripts_v2/test.py run` 必须 **0 FAIL / 0 新 DIFF**；
6. **fix 单独提交**，与 case 分开。

**为什么**：保证每个修复是**通用、可验证、防回归**的。没有已提交的测试，
"修复"就只是猜测。

---

## 2. TDD 流程

`scripts_v2/tdd_loop.py`（96 行）。docstring：每个 open 的 `todo_v2.yml` 条目
走固定的 agent 序列（任务书 → 报告契约 → git 守门 → 回归 → 全量套件 gate → done → 提交），
**单条目尝试次数无上限** —— 条目保持 open 直到验证通过，绝不因尝试耗尽而跳过。

### CLI（`tdd_loop.py:36-92`）

| flag | 含义 |
|---|---|
| `--agent PROFILE` | agent profile（`config.json["agent"]`，默认第一个） |
| `--max-iterations N` | 全局循环保险丝，默认 100（**限制处理条目数，不是单条目尝试上限**） |
| `--entry ID` | 聚焦单条目 |
| `--commit ID` | 人工补录提交 |
| `--reopen ID` | 重新打开一个 skip 条目 |

> `-j N` 出现在 docstring 里但 **argparse 里没定义**；jobs 走
> `getattr(ctx.args, 'jobs', 16)`。

### 流程定义（默认模式）

`scripts_v2/edd/modules/tdd_mods.py` 的 `tdd_flow`：

```
todo_parse                          校验 todo_v2.yml 格式
loop[entry_loop, cond=has_open_entry, max_iter=args.max_iterations]:
    todo_next_entry                 取第一个可分发的 open 条目
    agent_tdd_task                  记录 head_before;调 agent 修 src/
                                       预检或 agent 调用失败 → AGENT_FAILED，整轮退出
    check_new_tests                 本轮新增 tests/ → 停机并保留文件
    check_report_contract           校验 agent 的 report.json
                                       need_help → 自动调 repair-test-case
                                       非 fixed → mark_reopen + RETRY
    check_git_guard                 守门(见 §4)
    branch[verify_kind]:
        unit    → unit_pytest       pytest tests/unit/<id>.py
        default → verify_regression 该测试 4 配置全 PASS
    verify_full_regression          全量套件 × 4 配置,增量同步 todo_v2.yml
    commit_src                      提交 src/ 修复
```

聚焦模式(`--entry`)与完整流程使用相同的守门语义;两者都不含变体自动收录步骤。

### 条目从哪来

`test.py run` → `verify.sync_todo_v2_incremental`（增量）；
TDD 的 gate `verify.run_full_regression` → `sync_todo_v2_from_results`（全量）。
规则（`edd/todo_v2.py:387-467`）：任一**真失败**配置（非 PASS/SKIP/NOT_FOUND）→ open；
全过 → done；只被 blacklist → skip；新测试追加；消失的测试删掉；人工管理的 `requirement` 不动。

`todo_v2.yml` 的结构：头部注释 + `- open:` 列表 + `- done:` 列表 + `- skip:` 列表。
**条目的"status"就是它所在的 YAML 段，不是条目里的字段**
（`edd/todo_v2.py:87-100`）。

---

## 3. gap 测试：格式梯子

"最便宜且能表达"的原则（`scripts_v2/edd/gap.py:1-16`、
`.github/skills/f2c-error-to-test/SKILL.md:29-44`）：

| 梯级 | 位置 | 要求 |
|---|---|---|
| 1. unit | `tests/unit/test_gap_<cause>.py` | pytest 必须 **FAIL** |
| 2. codegen_check | `tests/codegen_check/<name>.f` | 声明 `C CODEGEN_CHECK` + `C CHECK:` 断言；**无** Fortran exe；`f2c_check.py` grep 生成的 `.cpp`/`.h` |
| 3. e2e_single | `tests/e2e_single/<name>.f` | `test.py` FAIL **且**有 Fortran 二进制 |
| 4. e2e_multi | `tests/e2e_multi/<name>/` | 同上 + `CMakeLists.txt` + `f2c_convert.txt` |

**命名**：前缀固定 `gap_`（unit 是 `test_gap_`）；前缀之后的部分取自**复现到的错误原因**，
**绝不用 stem**（禁 `gap_<stem>`）；冲突时递增 `_2`/`_3`。

**构建 flag 标记**（`f2c-error-to-test/SKILL.md:46-99`，
`tests/cmake/alforce_test.cmake:267-291`）：
`C NEEDS_FNO_AUTOMATIC`、`C NEEDS_NO_PREPROCESS`、`C NEEDS_FIXED_FORMAT`、
`C NEEDS_NO_IMPLICIT_SAVE`。`-fno-automatic` 陷阱是最常见的**假 DIFF**来源。

**验证必须走** `python3 scripts_v2/test.py run --filter <name>`，
**绝不**自己写 `verify_gap.sh`。

**脚本侧提交**：`gap.py:47-78` `classify_gap_test_path` 返回
`(format, test_name, commit_path)`；`error_to_test_mods.py:331-374` 的 `et_commit`
用 `gap_commit_message`（`"gap: <cause words>"`）提交，然后
`todo_v2.upsert_entry`（id 用**真实测试名**）。agent **必须把文件留成未跟踪**，由脚本提交。

---

## 4. git 守门（TDD 期间）

`edd/tdd.py` `git_guard_check(root, entry, head_before)` 强制：

1. `git_head(root) == head_before` —— **agent 不许自己 commit**；
2. `tests/` 下**没有** modified/deleted 文件（不许**弱化**已有测试）；
3. `src/` 下至少有一个 dirty/untracked 文件（`src_dirty`），否则"no src/ changes found"。

返回错误列表（空 = ok）。`tdd_mods.check_git_guard`：

- **本轮新增 `tests/` 文件 → 停机**：`agent_tdd_task` 在 agent 运行前记录
  `tests/` 快照（已跟踪文件摘要 + 未跟踪/暂存路径）；修复后任一本轮新增的
  `tests/` 文件（未跟踪或 `git add` 暂存）都停止本轮、**保留文件**（不删除、
  不 stash、不提交），若条目已被增量同步标 done 则先重新打开。本轮之前就存在的
  未跟踪文件不算本轮产物，原样保留。
- 只恢复 **modified/deleted** 的测试（`git_checkout`）；
- **硬失败**（"no src/ changes" / "agent made a git commit"）无法自愈 →
  若条目已因增量同步变 done 就收尾，否则回滚 dirty `src/` 并 EXIT（条目留 open 给下次）；
- 其它守门失败 → `_retry_reopen`（把条目改回 open 再 RETRY）。

### 临时探针与 gap 入库（不再自动收录变体）

普通 TDD 只修复已有条目，**不自动生成或收录变体测试**。fixer 可以用临时探针
调查根因，但探针只能放在仓库外或修复结束前删除，不得留在 `tests/` 下。任何新
发现的合法红例都走普通 gap 的**提炼 → 参考验证 → 复现 → 入库**路径（`error-to-test`），
由该路径的验证（Fortran 参考可构建运行 + 修前 alforce FAIL）把关，而不是用 fixer
的临时文件代替。仓库中已有的变体与回归保留不动。

---

## 5. 报告契约（agent 交回的 `report.json`）

`config.json["prompt"]["tdd"]` 定义形状；`edd/report.py:109-195` 校验：

```json
{"schema_version": 1, "id": "<entry_id>",
 "conclusion": "fixed|not_fixed|need_help",
 "root_cause": "…", "files_changed": ["src/…"],
 "verification": [{"command": "…", "result": "pass|fail", "note": "…"}]}
```

校验要点：schema_version、id 匹配、conclusion 合法、
`files_changed` 非空且限于 `src/`（`need_help` 豁免）、
`verification` 非空且含 pass|fail、`root_cause` 必填。

---

## 6. 修完提交

`edd/tdd.py:68-99` `commit_src`：**只提交 report 里 `files_changed` 的文件**；
未声明的 dirty `src/` 文件留下并警告；消息 `fix: <id> — <fail_type>`；
作者 `{git user}/{agent_name}`。**提交失败只警告**，条目状态不变
（提交独立于 done —— 外部 harness 可能接管提交）。

`--commit ID` 是人工补录路径（`tdd.py:105-142`）：校验报告契约 + 条目 must be done，
然后只提交 `src/`，删掉已消费的 report。

---

## 7. `src/` 修改纪律（写进代码之前先读 `AGENTS.md` 一~六节）

改 `src/` 时反复会被用到：

1. **根因，不是症状**（§5）：绝不直接改生成的 C++（只能做快速假设验证，
   `AGENTS.md` §5 "Never fix generated C++ directly"）。永久修复**必须**在 `src/`。
2. **语义权威**：修复必须读**定义该行为的那个结构**，不是"恰好与当前失败 case 一致的代理"。
   提交前枚举所有能通过该 case 的根因假设；若多于一个存活，加一个**区分性测试**
   把它们分开，或明确挑出"从权威派生"的那个、点明其余是代理。
3. **最小改动**（§2/§3）：单职责、不投机、不动相邻代码、不删既有死代码（只提一句）。
4. **别碰 `tests/blacklist.json`** —— 用户独控（见 [`testing.md`](testing.md)）。
5. **别碰 `f2c_state.json`** —— 只 `edd_loop.py` 能写。
6. **英文 commit**（§11）：`fix:` / `refactor:` / `feat:` / `gap:` / `upd:`，
   subject 与 body 都不得含中文。

**提交信息里**别忘 `Co-Authored-By: Claude Code <noreply@anthropic.com>`（本会话约定）。

---

## 8. 与 EDD 的接口

TDD 不是独立跑的 —— 它是 EDD `--fix` 子流程的一环：

```
EDD stem FAIL (且命中 fix_trigger_states)
   → error-to-test agent 造最小复现 + 脚本提交 (gap:)
   → 注册 todo_v2.yml (open)
   → tdd_loop.py 清空全部 open 条目 (本文件)
   → edd_reconvert (src/ 变了 → 重转)
   → 外循环重测该 stem
```

完整流程伪代码/流程图见 [`../docs/project/workflows.md`](project/workflows.md)
（其 TDD 章 §2 与本节一致）。
