# Fix: `transfer1` — TRANSFER intrinsic, lexer identifier splitting, and f2c_double type fix

## 问题描述

`transfer1.f` 使用 `TRANSFER` 内建函数将 `INTEGER` 的二进制位拷贝到 `REAL` 和 `DOUBLE PRECISION` 变量中。转换过程中发现三个问题：

### 问题 1：词法分析器将标识符错误拆分

`PROGRAM PrintBinaryRepresentation` 中的标识符 `PrintBinaryRepresentation` 被词法分析器拆分为 `PRINT`（关键字）+ `BinaryRepresentation`（标识符），导致生成的 C++ 中包含无效的 `f2c::write(6, binaryrepresentation.data())` 语句。这是由于 `_find_keyword_split()` 方法将关键字 `PRINT` 作为标识符前缀拆分。

### 问题 2：f2c_double 类型尺寸错误

当使用 `--real8`（对应 Fortran 编译器的 `-r8`）时：
- Fortran: `REAL` → 8 字节，`DOUBLE PRECISION` → 也是 8 字节（两者相同类型）
- C++（修改前）: `f2c_real` = `double` (8 字节)，`f2c_double` = `long double` (10+ 字节)

`f2c_double` 被定义为 `long double` 是错误的。在 `-r8` 模式下，Fortran 的 `DOUBLE PRECISION` 与 `REAL` 是相同类型（8 字节），而非 16 字节。`long double` 的 80 位扩展精度格式与 `DOUBLE PRECISION` 的 IEEE 754 64 位格式完全不同，导致 `TRANSFER` 位拷贝结果错误（输出 0.0 而非正确的反规格化数）。

### 问题 3：类型相等导致重复重载

修复 `f2c_double = double` 后，当 `F2C_REAL_IS_DOUBLE` 启用时，`f2c_real == f2c_double == double`，导致 `f2c_complex` 和 `f2c_dcomplex` 的运算符重载以及 `intrinsics.h` 中的泛型函数重载出现重复定义。

## 修改方案

### 1. `deepf2c/lexer/lexer.py` — 阻止 I/O 关键字拆分标识符

将 `PRINT`、`WRITE`、`CLOSE` 添加到 `_NON_SPLIT_KEYWORDS` 集合中，防止这些 I/O 关键字作为标识符前缀被错误拆分。

### 2. `deepf2c/runtime/common.h` — 修复 f2c_double 类型

- 将 `f2c_double` 固定为 `double`（始终 8 字节），移除条件编译的 `long double` 分支
- 将 `#ifdef F2C_REAL_IS_DOUBLE` → `#ifndef F2C_REAL_IS_DOUBLE` 用于 `f2c_double` 运算符重载块，避免与 `f2c_real` 重载冲突

### 3. `deepf2c/runtime/intrinsics.h` — 条件编译 f2c_double 重载

为 `anint`、`abs`、`real`、`cosh`、`sinh`、`tanh` 的 `f2c_double` 重载添加 `#ifndef F2C_REAL_IS_DOUBLE` 保护，避免与 `f2c_real`（同为 `double`）重载冲突。

## 影响范围

- 涉及文件：`deepf2c/lexer/lexer.py`、`deepf2c/runtime/common.h`、`deepf2c/runtime/intrinsics.h`
- 正向影响：所有使用 `TRANSFER` 且有 I/O 关键字前缀标识符的测试均受益
- 回归风险：中 — `f2c_double` 改变影响所有使用 `DOUBLE PRECISION` 的测试。条件编译保护确保 `-r8` 与非 `-r8` 模式下均有正确重载

## 状态

- [x] `transfer1.f` — PASS
