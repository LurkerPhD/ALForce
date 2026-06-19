# Copilot Instructions for DeepF2C

> 完整的 Agent 指令见 [`AGENTS.md`](../AGENTS.md)。
> 通用行为准则见 [`CLAUDE.md`](../CLAUDE.md)（Think Before Coding / Simplicity First / Surgical Changes）。

## Project Overview

DeepF2C is a Fortran-to-C++ transpiler targeting **ABI-level compatibility**. Mixed F77/F90/extended-syntax Fortran files are incrementally converted to C++ such that all three calling patterns work:
- Converted C++ → C++
- Converted C++ → unconverted Fortran
- Unconverted Fortran → converted C++

**Reference compiler**: ifort (2021.4.0). gfortran is secondary.

**Requirements**: Python 3.8+, g++ 8+, ifort (2021.4.0), CMake 3.14+. Prefer `pypy3` over `python3` when running scripts (faster); fall back to `python3` if `pypy3` is unavailable.

> **PyPy3 compatibility**: `pypy3` on this system is Python 3.9, which does NOT support PEP 604 union syntax (`str | None` → use `Optional[str]`) or PEP 701 nested f-string quotes (`f"{"x" if c else "y"}"` → extract to temp variable first). PEP 585 generics (`list[str]`, `dict[str, int]`) work fine.

## Intermediate JSON Format

Pipeline steps communicate through JSON files. AST is serialized via `ast_to_dict()` using `__type__` discriminator keys. When reading intermediate JSON, always check for `__type__` before inspecting fields. `NodeType` enum values serialize as their `.value` (integer).

## Compiler-Specific Notes

- **ifort vs gfortran**:
  - RECL units: ifort uses 4-byte words for unformatted RECL; gfortran uses bytes. Generator checks `fortran_compiler != "gfortran"` to multiply RECL by 4.
  - Function name suffix: gfortran appends `_`, ifort does not. `name_suffix`: `"_"` for gfortran, `""` for ifort.
  - PAUSE: ifort blocks on stdin even when stdin is `/dev/null`; gfortran continues on EOF.
  - Some gfortran extensions (`wall_time`, `date`, `time`) unavailable in ifort — blacklisted.
- **Test sources**: ASCII-only output (Chinese chars cause ifort errors). DEC STRUCTURE/RECORD `.f90` files need `-fixed`.
- **Format detection**: `pipeline_utils.py` — `.f90`/`.f95`/`.f03`/`.f08` → free-format; all others → fixed-format.
- **C++ standard**: Generated C++ compiles with `-std=c++17`.

## Copilot Task Runner (Meta-Tooling)

`loop.py` iterates through `todo.md` pending items and calls `copilot -p` for each. Supports `--wait N`, `--max-iter N`, `--no-todo`. Not to be confused with `run.py`.

## ⚠️ Critical Rule: Never Modify `run_blacklist.json`

The file `run_blacklist.json` is **managed exclusively by the project owner**. Do NOT add, remove, or change any entry in it under any circumstances. If a test cannot be fixed due to a compiler limitation or external factor, report it to the project owner instead.

## Pre-Commit Checklist

Before every commit:
1. Run full regression: `pypy3 run.py --real8 --int8 --clean`
2. Update `PROGRESS.md` (toggle `[ ]` → `[x]`, update stats)
3. Add spec doc `docs/spec/NN-my-fix.md` if fixing a test
4. Commit with `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`

If `pypy3` is unavailable, use `python3` instead.

## Common Friction Patterns (Historical)

| Issue | Prevention |
|-------|-----------|
| False DIFF from stale Fortran cache | Suspect DIFF? Run `--run fort <name>` first to refresh |
| Forgetting `PROGRESS.md` update | Update immediately after each PASS |
| Skipping full regression before commit | Always `run.py --real8 --int8 --clean` — single-test is not enough |
| C++ keyword collision (`short`, `long`, `class`, `delete`) | Check against C++ keywords during codegen |
| `f2c_complex` narrowing under `--real8` | Use `static_cast<f2c_r4>` explicitly |
| 0-based indexing in generated code | Always use `operator()` (1-based), never `operator[]` |