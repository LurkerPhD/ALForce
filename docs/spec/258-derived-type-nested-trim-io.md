# 修复 nested derived type 和 TRIM 在 I/O 中的空字符问题

## 问题描述

两个相关的测试用例：
1. `test/derived_type_nested.f90` — 嵌套 derived type + A 格式 I/O，C++ 输出含有 `\0` 空字符
2. `test/trim.f` — TRIM 函数在字符串拼接/列表定向 I/O 中含有多余的空字符/空格

### 具体现象

**derived_type_nested**: 使用 `write(6, '(a)'), trim(p%name)` 时，C++ 输出包含空字符：
```
Fortran: Alice
C++:     Alice\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0
```

**trim**: 使用列表定向输出 `trim(original_string)` 与字符串拼接时：
```
Fortran: Trimmed  string:  Hello, Worldend
C++:     Trimmed  string:  Hello, World      end  (含尾随空格)
```

## 原因分析

### 问题 1: `write_one_fmt` 中 A 格式无宽度输出

`write.h` 的 `write_one_fmt` 函数在处理 `(A)` 格式（无宽度）的 fstring 时，直接写入完整缓存区 `fwrite(val.data(), 1, val.capacity(), fp)`，包括了尾随的空字符（`\0`）。

Fortran 中 `(A)` 格式输出 CHARACTER 变量时，会裁剪尾随空格。

### 问题 2: `trim()` 返回结果未空间填充

`fortran_string.h` 中 `fstring<N>::trim()` 的默认构造使用 `memset(data_, 0, N)` 填充空字符，然后只复制了有效字符。剩余字节为空字符而非空格。

当结果用于字符串拼接 `std::string + fstring<N>` 时，拼接操作使用完整的 N 字节，将空字符/尾随空格也拼入结果字符串。

### 问题 3: 代码生成器直接将 TRIM() 翻译为 `.trim()`

`generator.py` 中 `TRIM` 的翻译输出 `.trim()`，返回的是 `fstring<N>` 类型，拼接时仍使用完整 N 字节长度。

## 修改方案

### 修改 1: `deepf2c/runtime/write.h`

在 `write_one_fmt` 的 fstring 处理分支中，当 A 格式无宽度（`_spec_w == 0`）时，裁剪尾随空格和空字符再输出。

### 修改 2: `deepf2c/runtime/fortran_string.h`

`fstring<N>::trim()` 在复制有效字符后，将剩余字节填充为空格（而不是保持空字符）。

### 修改 3: `deepf2c/codegen/generator.py`

将 `TRIM` 内建函数的翻译从 `.trim()` 改为 `.to_string()`，后者返回 `std::string`（使用 `len_trim()` 确定长度，不含尾随空格），使得字符串拼接操作使用正确的长度。

## 变更文件

1. `deepf2c/runtime/write.h` — `write_one_fmt` 中 `A` 格式无宽度时裁剪尾随空格/空字符
2. `deepf2c/runtime/fortran_string.h` — `fstring<N>::trim()` 填充剩余字节为空格
3. `deepf2c/codegen/generator.py` — `TRIM` 翻译使用 `.to_string()` 替代 `.trim()`

## 影响范围

- **derived_type_nested**: ✅ 修复（原 convert 失败 → PASS）
- **trim**: ✅ 修复（原 convert 失败 → PASS）
- 其他 string/character 测试: 无影响（回归测试通过）
- 编译失败的 `character_func` 和 DIFF 的 `string_compare`/`string_concat` 为现存问题，与本次修改无关
