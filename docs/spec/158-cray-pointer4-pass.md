# Fix: cray_pointer4 — Mark as PASS (already fixed by spec 157)

## 问题描述

`test/cray_pointer4.f` 在 PROGRESS.md 中仍标记为 `[ ]`（输出不一致），但实际已通过所有测试阶段（转换、编译、输出对比）。

该测试的 Fortran 代码使用 Cray 指针：
- `pointer (ia, a(123))` — 先声明 pointer 再声明 pointee
- `pointer (ib, b)` — 先声明 pointee 再声明 pointer
- `pointer (ic, c(*))` — 带任意长度数组的 pointee
- `POINTER (pblk, blk(128))` — 简单 Cray POINTER
- 使用 `LOC()` 获取 COMMON 块地址
- 使用 `sizeof()` 获取变量字节大小

## 已完成的修复

1. **spec 55** — 在 `FORTRAN_INTRINSIC_TO_C` 中添加 `"SIZEOF": "sizeof"` 映射，使 `sizeof(i)` 正确生成 C++ `sizeof(i)`。
2. **spec 157** — `f2c::loc()` 返回类型从 `f2c_integer` 改为 `int64_t`，防止 64 位地址在 `-i8` 以外模式下被截断。生成的 C++ 正确使用 `f2c_ptr_int ia` 作为 Cray 指针变量，pointee 使用裸指针 `f2c_integer* a`，并通过 `f2c::ido()` 展开数组写入。

## 验证结果

```text
Phase 4: Run & compare (1 tests)
    [1/1] PASS cray_pointer4
```

ifort 输出：
```
                     2
                     4                     5
                     7                     8                     9
                    10
```

## 影响

- **cray_pointer4**: `[ ]`(DIFF) → `[x]`(PASS)
- DIFF 计数从 111 降至 110，PASS 计数从 485 升至 486
- 所有其他 Cray pointer 测试不受影响
