# fix: ifort -i8 下 LOGICAL 类型大小修正 — `SIZEOF(logical)` 在 ifort 带 `-i8` 时返回 8 字节

## 问题描述

`test/sizeof.f` 使用 `SIZEOF` 内禀函数打印各类型变量的大小。当使用 ifort 编译且指定 `-i8`（`--int8`）时，`LOGICAL` 类型变量的大小为 8 字节，但生成的 C++ 代码中 `f2c_logical_t` 定义为 `int32_t`（4 字节），导致输出不一致。

**Fortran 输出**（ifort `-i8`）：
```
Size of logical:                       8  bytes
```

**C++ 输出**（g++，4 字节 `f2c_logical_t`）：
```
Size of logical:                       4  bytes
```

## 修改方案

修改 `deepf2c/runtime/common.h` 中的 `f2c_logical_t` 类型定义。原有代码根据编译器分别处理：

```cpp
// Before:
#ifdef F2C_INTEGER_IS_I8
#ifndef F2C_COMPILER_IFORT
using f2c_logical_t = int64_t;   // gfortran -i8: 8-byte logical
#else
using f2c_logical_t = int32_t;   // ifort -i8: 4-byte logical  ← 错误
#endif
#else
using f2c_logical_t = int32_t;
#endif
```

但实测 ifort 2021.4.0 在 `-i8` 下，`SIZEOF(LOGICAL)` 返回 8，说明 `LOGICAL` 和 `INTEGER` 一样被提升为 8 字节。

**修复**：移除编译器分支，当 `F2C_INTEGER_IS_I8` 定义时统一使用 `int64_t`：

```cpp
// After:
#ifdef F2C_INTEGER_IS_I8
using f2c_logical_t = int64_t;   // -i8: 8-byte logical (gfortran + ifort)
#else
using f2c_logical_t = int32_t;
#endif
```

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/runtime/common.h` | 移除 `F2C_COMPILER_IFORT` 分支，`-i8` 下统一使用 `int64_t` |

## 测试结果

```
$ python3 run.py sizeof --fc ifort --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS sizeof
...
Overall                  1       1       0       0       0
```

回归测试：所有已有 PASS 的 LOGICAL 相关案例（`btest`、`logical_a_or_b`、`logical_ops`、`logical_star_4`、`xor`、`and`、`or`、`not`、`logical_eqv_neqv`、`data_types` 等）在 `--int8 --real8` 下均保持 PASS。
