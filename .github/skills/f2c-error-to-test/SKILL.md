---
name: f2c-error-to-test
description: 'Given a Fortran .f file that alforce fails to convert, isolate the unsupported syntax and produce a minimal test case under tests/ in the cheapest adequate format (unit test, codegen_check, or e2e). Use when: alforce pipeline errors on a file, g++ rejects generated C++, or C++ output differs from Fortran output. Trigger words: gap, minimal, reduction, failing test, f2c failure.'
argument-hint: '<path/to/file.f> [more files...] — Extract minimal failing test cases from Fortran source files'
user-invocable: true
---

# F2C Error → Test — Minimal Test Case Reducer

> Extract failing Fortran → C++ conversion patterns into standalone minimal test cases
> under `tests/`. **Delivery depends on invocation mode**:
> - **Inside automated `FixWorkflow` / `edd-error-to-test`**: leave the verified
>   `tests/*gap_*` files **untracked** and STOP (do **not** run `git add` / `git commit` —
>   orchestration `u_et_commit_gap` validates and commits them).
> - **Standalone manual mode**: commit only after passing all format criteria
>   and getting explicit authorization to commit.

## When to Use

- alforce pipeline **parse fails** or **code generation fails** on a Fortran source
- `g++` **compilation fails** on generated `.cpp` / `.h`
- **Runtime output differs** between Fortran and C++ executables

## Test Format — Cheapest Adequate First

Start at the top; move down only when a cheaper format cannot express the failure:

| # | Format | Location | Cost | Right when the failure shows up as... |
|---|--------|----------|------|---------------------------------------|
| 1 | **unit test** | `tests/unit/test_gap_*.py` (`pytest`) | Python only, no compiler | A Python-level assertion on pipeline/HIR/CppIR/emitter catches it |
| 2 | **codegen_check** | `tests/codegen_check/gap_*.f` (`C CODEGEN_CHECK` + `C CHECK:`) | pipeline + grep, no g++/run | Wrong behavior is visible in generated `.cpp`/`.h` text |
| 3 | **e2e_single** | `tests/e2e_single/gap_*.f` | gfortran/ifort + g++ + run + diff | Bug only appears at build or runtime and fits in one file |
| 4 | **e2e_multi** | `tests/e2e_multi/gap_<name>/` (`CMakeLists.txt` + `f2c_convert.txt`) | multi-file build + run + diff | Needs cross-file interaction (COMMON, cross-file CALL, MODULE consumers) |

- Runtime DIFFs often reduce to a codegen symptom: inspect generated C++ first.
- Write `src/` fixes NEVER here (`alforce-tdd` handles `src/` after extraction commits).

## Condition-Triggered References (read on demand)

| When you need / hit... | MUST read |
|---|---|
| Build-flag markers (`NEEDS_*`), `-fno-automatic` trap, 4-config Fortran baseline, float traps, or per-format validity tables | [`references/markers-and-baseline.md`](references/markers-and-baseline.md) |
| Step-by-step syntax reduction procedure, gdb/objdump/nm tools, templates, or common NASTRAN gap patterns | [`references/reduction-examples.md`](references/reduction-examples.md) |

## Step 5 — Verify & Deliver

```bash
# e2e formats: 4-config Fortran baseline (with -J /tmp/f2c_mod_$$ if using modules; see markers-and-baseline.md)
# any format: alforce suite entry MUST fail on current src/ (use full exit status; do not pipe to grep as verification)
python3 scripts_v2/test.py run --no-sync --filter <name>

# unit tests (must also pass `ruff check`)
pytest tests/unit/test_<name>.py -q && ruff check tests/unit/test_<name>.py
```

- **Automated `FixWorkflow` / EDD extraction**: once verified, **leave the new `gap_*` files untracked under `tests/` and STOP** — run zero git write commands.
- **Standalone manual extraction**: commit only the verified failing test paths (`gap: <name> — <reason>`, English message) without touching `src/`.

## Mandatory Guards & Discipline

- **禁止“只转生产者、不转消费者”的 gap**：MODULE 生产者只有在所有消费者都转 C++ 时才能转。`f2c_convert.txt` 必须要么列出 producer + 全部传递闭包 consumer，要么案例完全不涉及“module 单转 + Fortran consumer 共存”。
- **Module `.mod` 污染守卫**：编译含 `module` 的 Fortran 验证时，gfortran / ifort 必须用 `-J /tmp/f2c_mod_$$`（或 `-module`）隔离 `.mod`；验证后删除临时目录，确保 `tests/` 下零 `.mod` 残留，绝不 `git add *.mod`。
- **White-box First（前 5 步先读源码）**：拿到 `[parse]` / `[transpile]` / `error[...]` 或生成的 `.h`/`.cpp` 编译错后，先读 `.f2c_work/*.json` 与抛出报错的 `src/alforce/` 源码再用单次内存态探针验证；禁止未先定位发射点就在大文件上盲跑多轮黑盒 `ddmin` 或并发缩减脚本；若伴随头文件在 `e2e_single`/`codegen_check` 中使用，同样必须 `gap_` 前缀命名（否则用 `e2e_multi`）。发现非确定性飘移先排查 `PYTHONHASHSEED`、无序 `set`/`dict` 遍历或求解器预算。
- **Temp-file constraint**：临时脚本/日志/中间产物只写 `.gitignore` 覆盖目录（`/tmp/*`、`build_*/`、`tests/cache/`）。

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`alforce-tdd`](../alforce-tdd/SKILL.md) | Next step: fix `src/` to make this test case pass |
| [`edd-loop`](../edd-loop/SKILL.md) | Outer loop consuming extracted test cases |
| [`onboard-project`](../../../ALCorpora/skills/onboard-project/SKILL.md) | Corpus build protocol & acceptance plan |
