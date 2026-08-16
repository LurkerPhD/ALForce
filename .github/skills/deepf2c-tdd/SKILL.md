---
name: deepf2c-tdd
description: 'Inner loop: iterative TDD cycle for deepf2c itself. Picks failing test cases from tests/, invokes agent (profile from config.json["agent"]) to fix src/, runs full regression. Trigger words: deepf2c tdd, inner loop, fix deepf2c, tdd_loop.py, regression test.'
argument-hint: '[--agent PROFILE] — Iterative TDD repair loop for deepf2c'
user-invocable: true
---

# deepf2c-tdd — Inner Loop: Iterative TDD Repair

> **🔧 This is the only skill authorized to modify `src/`.** Every change must
> be driven by a committed failing test case in `tests/`. No speculative fixes,
> no "while we're here" refactors.

> Improve deepf2c by fixing one failing test case at a time. Each iteration: run
> regression → pick first failure → invoke agent → verify → advance.

## When to Use

- deepf2c has failing tests in `tests/` (DIFF, BUILD_FAIL, or F2C_FAIL)
- You need to fix a deepf2c bug identified by a minimal test case
- After extracting a gap via `f2c-error-to-test`, you need to make it pass

## Workflow

Standard procedure:

```bash
# 1. Generate todo.md from latest build logs
python3 run.py --update-only

# 2. Let tdd_loop.py drive the full TDD cycle
python3 tdd_loop.py --agent opencode1   # optional: select agent profile
```

`tdd_loop.py` handles the rest internally:

1. Read `todo.md` → pick first FAIL/DIFF
2. Call agent (profile from `config.json["agent"]`, or `--agent`) to fix `src/`
3. Full regression via `python3 run.py` (all 4 configs) — must show 0 FAIL, 0 DIFF
4. Commit fix via the [`commit-fix`](../commit-fix/SKILL.md) skill (English message)
5. Repeat until all tests PASS

The agent backend is a profile in `config.json["agent"]`; `--agent` selects it.

If the agent fails to fix a test case after one iteration (the test still
appears in `todo.md`), `tdd_loop.py` will pick it up again on the next pass.
Manual inspection may be needed for complex cases.

## Tools
```

| Tool | Role |
|------|------|
| `tdd_loop.py` | Automated TDD loop: run tests, pick failure, call agent, repeat |
| `agent_runner.py` | Unified interface for profiles defined in `config.json["agent"]` |
| `run.py` | CMake-based regression: build Fortran, convert, build C++, compare |
| `run_pipeline.py` | Run deepf2c pipeline stages individually |
| [`commit-fix`](../commit-fix/SKILL.md) | Commits a passed fix via the agent (English message, staged paths only) |

## Prompt Template

The `prompt.tdd` key in `config.json` encodes the inner loop instructions sent to the
agent on each iteration. Currently:

1. Fix deepf2c `src/` to make the test PASS
2. Full regression — `run.py` and `run.py -i8`, 0 FAIL, 0 DIFF
3. Update `todo.md`
4. Commit with English message via the [`commit-fix`](../commit-fix/SKILL.md) skill
   (`prompt.commit_fix` in `config.json`)

## Bridge to Outer Loop (Three-Skill Handoff)

**deepf2c-tdd only modifies `src/` and only accepts input from `tests/`.**

This skill is the **third** step in a three-skill pipeline:

```
edd-loop  →  edd-error-to-test  →  deepf2c-tdd  →  edd-loop (verify)
encounters     isolates test      fixes src/       rebuilds + benchmarks
   FAIL          commits it        regresses        promotes on PASS
```

**Entry criteria:** a failing test case must already be committed under `tests/`
before this skill engages. The test was produced by `f2c-error-to-test` from an
outer-loop failure. Do not accept problems directly from edd loop.

**Exit criteria:** full regression (`run.py` + `run.py -i8`) shows 0 FAIL 0 DIFF,
and the fix is committed. Then return control to `edd-loop` for verification.

**Scope:** if a fix requires changes outside `src/` (e.g., documentation),
those must be committed separately from the src/ fix.

## 新权威资料必须更新到知识库

修复过程中获得的**新权威资料**（经实证/官方文档确认的 ABI 布局、符号表、
编译器行为、转译方案，而非临时调试结论）必须回写知识库（RAG `刀盾`）：

- **判断标准**：可在未来其他算例/修复中复用的确定性事实（如 libgfortran
  `_gfortran_st_inquire` ABI 偏移、unit→fd 顺序分配规律、weak 符号桥模式、
  ifort 平台能力边界）。
- **写入位置**：`/home/lurker/rag/kb/刀盾/<分类>/` 下新增 `.md`（分类参考
  `fortran-standard/`、`gfortran-manual/`、`ifort-manual/`、`deepf2c-spec/`）。
  知识库文件系统只读，通过 RAG 服务上传 API 写入：
  ```bash
  curl -s -X POST http://127.0.0.1:8000/api/upload \
    -F "kb=刀盾" -F "files=@<doc>.md;filename=<分类>/<doc>.md"
  ```
- **同时写入 skill**：若该资料与生产算例（NASTRAN 混合构建）或问题处理流程
  强相关，同步更新 `nastran95-build`（生产算例）与本 skill 的知识小节。
- 完成标准：`search_kb("刀盾", "<资料关键词>")` 能检索到新文档。
- 反例（不要写入）：仅本次生效的临时 hack、未实证的猜测、与既有知识重复的内容。

## 混合构建跨语言 unit I/O（知识速查）

NASTRAN 混合构建中，Fortran main `OPEN(UNIT=5, FILE=...)` 打开的文件，
C++ 侧 `UnitManager`（预连接 unit 5=stdin）不可见。修复要点：

- **gfortran 正道**：`_gfortran_st_inquire`（weak 符号桥，同
  `_gfortran_flush_i4` 模式）查询 OPENED+NAME 后 `open_unit` 接管；挂在
  `get_fp()` 的 `unit==5 && fp==stdin` 分支（对称 unit 6）。
- **已证伪**：fd 编号法（unit→fd 顺序分配，无固定规律）、`/proc/self/fd`
  扫描（不通用）、ifort `for_inquire` 逆向（私有 keytable，ad hoc 禁止）。
- **ifort 边界**：libifcore 无 unit 状态查询导出，无正道解法。
- 详见知识库 `fortran-standard/04-混合构建跨语言unit-IO同步.md`。

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`f2c-error-to-test`](../f2c-error-to-test/SKILL.md) | Bridge: reduce outer-loop failures to minimal test cases |
| [`edd-loop`](../edd-loop/SKILL.md) | Outer loop: 1-by-1 incremental replacement for real projects |
| [`convert`](../convert/SKILL.md) | Bulk f2c conversion pipeline |

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
