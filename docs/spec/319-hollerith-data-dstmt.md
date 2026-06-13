# fix: hollerith_data — DATA statement with HOLLERITH constants for INTEGER, INTEGER array, and CHARACTER variables

## 问题描述

测试用例 `test/hollerith_data.f` 使用 HOLLERITH 常量对 INTEGER、INTEGER 数组和 CHARACTER 变量进行 DATA 初始化：

```fortran
INTEGER*4 i, iarray(2)
CHARACTER*10 c
data i /3h301/
data iarray /4H1234, 4H4567/
data c /10HHELLOWORLD/
```

该用例已在已有实现中 PASS，无需修改。

## 实现现状

### 解析阶段

lexer/parser 正确识别 `3h301`、`4H1234`、`10HHELLOWORLD` 等 Hollerith 常量，生成 `Literal` AST 节点，属性 `lit_type: "HOLLERITH"`。

### 代码生成阶段

已有下列辅助函数正确处理 Hollerith 常量：

1. **`_hollerith_to_int_str(h_str, int_size=8)`** — 将 `"3h301"` 等 Hollerith 字符串按小端序（little-endian）打包为 64-bit 整数字面量。赋值给 `f2c_i4`（32-bit）时，编译器截断为低 32 位，恰好对应前 4 个字符（'3', '0', '1', 空格填充）。

2. **`_hollerith_to_chars(h_str)`** — 提取 Hollerith 字符串的字符内容（如 `"4H1234"` → `"1234"`）。

3. **`_hollerith_or_char_str(val_node, is_char_context)`** — 根据目标是否为 CHARACTER 类型，自动选择返回 C 字符串字面量或委托给 `_expr_str`。

4. **`_data_value_to_cpp(raw, ctype)`** — 处理 DATA 语句中的 HOLLERITH 元组，根据 ctype 决定调用 `_hollerith_to_int_str` 或输出字符串字面量。

### runtime

`runtime/f2c_data.h` 中的 `f2c::data_var<T>` 包装类支持从整数字面量初始化，编译期会自动处理截断。

## 测试结果

```text
$ python3 run.py hollerith_data --int8 --real8 --clean --run diff --compare-mode live

Phase 1: Configure ...
  ✓ Configure done

Phase 2: Build & run Fortran (1 tests)
    [1/1] f2c_hollerith_data_ifort ... ✓
  ✓ hollerith_data output saved

Phase 3: Convert Fortran → C++ (1 tests)
    [1/1] hollerith_data ... ✓
  1 converted  (total: 1)

Phase 4: Build C++ executables (1 tests)
    [1/1] f2c_hollerith_data_cpp ... ✓
  1 built  (total: 1)

Phase 5: Run & compare (1 tests)
    [1/1] PASS hollerith_data
```

输出对比：

| 来源 | 输出 |
|------|------|
| ifort | `Hollerith to Integer:    540094515` |
| C++  | `Hollerith to Integer:     540094515` |

| 来源 | 输出 |
|------|------|
| ifort | `Hollerith to Integer Array:    875770417   926299444` |
| C++  | `Hollerith to Integer Array:     875770417    926299444` |

| 来源 | 输出 |
|------|------|
| ifort | `Hollerith to Character: HELLOWORLD` |
| C++  | `Hollerith to Character: HELLOWORLD` |

## 变更文件

无代码变更。该用例在现有实现中直接 PASS。
