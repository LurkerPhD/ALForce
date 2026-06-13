# fix: CHARACTER*N initialization at declaration with substring print — PASS

## 问题描述

Test case `test/f90_assign_char_at_decl.f90` declares a `CHARACTER*512` variable with initialization at declaration point, then prints a substring `(:5)`:

```fortran
program main
Character*512 :: SDLUCT_prevfname = '1'
print*,SDLUCT_prevfname(:5)
end
```

Expected output: ` 1    ` (leading space, character '1', 4 trailing spaces).

## 修改方案

The existing generator and runtime already fully support this pattern:
- `CHARACTER*N :: var = 'val'` → `static f2c::fstring<N> var = "val";` via `f2c_string<N>` in `runtime/fortran_string.h`
- Substring `(:5)` → `.substr(1, 5)` via the substring transformation in `codegen/generator.py`
- List-directed `PRINT*, var(:5)` → `f2c::write(6), var.substr(1, 5);` via I/O codegen

No code changes required — the test PASSed on first run.

## 变更文件

| File | Change |
|------|--------|
| *(none)* | No changes to runtime or pipeline scripts |

## 测试结果

```
$ python3 run.py --run diff --fc ifort --int8 --real8 --clean f90_assign_char_at_decl
Phase 4: Run & compare (1 tests)
    [1/1] PASS f90_assign_char_at_decl
```
