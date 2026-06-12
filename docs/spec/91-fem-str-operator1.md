# 91 — 支持 CHARACTER*(PARAMETER) 字符串拼接 (fem_str_operator1)

## 问题描述

`test/fem_str_operator1.f` 测试 Fortran 字符串拼接的各种模式，包括字符串常量+变量、变量+变量、多个拼接、子串拼接、自拼接等，并且含有 COMMON 块中的 CHARACTER 变量。

该案例在 C++ 编译阶段失败（C++编译失败），原因有两方面：

1. **CHARACTER*(idlen) 中 PARAMETER 引用未解析**：Fortran 中 `CHARACTER*(idlen) :: A` 中 `idlen` 是 PARAMETER 常量（值为 20），但解析器将其标记为 `length = -1`（可变长度），导致代码生成器默认生成 `f2c::fstring<1>` 而非 `f2c::fstring<20>`，并使 COMMON 块大小从 20 字节错误计算为 1 字节。

2. **字符串连接运算符缺失 `char + fstring<N>` 和 `std::string + fstring<N>`**：生成代码如 `('"' + d) + '"'` 中，`char` 通过 `fstring<N>::operator const char*()` 隐式转换为指针，导致 `char + const char*` 产生指针算术而非字符串拼接，输出二进制垃圾数据。

3. **`fstring<N>` 拼接运算符错误使用 `len_trim()`**：所有 `fstring+N` 拼接运算符使用 `len_trim()` 截断尾部空格，但 Fortran 语义要求保留所有字符（含空格填充）。

4. **输出分隔符未识别 `std::string` 为字符类型**：Fortran 连续 CHARACTER 输出项间无分隔符，C++ 端 `write_one_default` 未将 `std::string` 识别为字符类型，导致多输出一个前导空格。

5. **字符字面量双重转义**：`_expr_str` 中多字符 CHARACTER 字面量存在多余转义（行 5800-5803 重复执行 `replace`），导致输出中出现 `\"` 而非 `"`。

## 修改方案

### 1. 解析器：支持 PARAMETER 引用解析 (`deepf2c/parser/parser.py`)

- 在 `FortranParser.__init__` 中增加 `self._param_values: Dict[str, int]` 字典
- 在 `parse_parameter()` 中，当 `PARAMETER name = integer_literal` 时，将 `name.lower() -> int` 存入 `_param_values`
- 在 CHARACTER 长度解析的 3 个分支（`CHARACTER*(name)`, `CHARACTER(LEN=name)`, `CHARACTER(name)`）中，遇到 IDENTIFIER 时先查 `_param_values`，若命中则直接使用整数值

### 2. 运行时：增加缺失运算符 (`deepf2c/runtime/fortran_string.h`)

- 增加 `char + fstring<N>` 友元运算符（防止指针算术）
- 增加 `fstring<N> + char` 成员运算符
- 增加 `std::string + fstring<N>` 友元运算符（防止隐式 `const char*` 转换导致的 strlen 越界）
- 增加 `fstring<N> + std::string` 友元运算符
- 将 6 个拼接运算符中的 `len_trim()` 全部改为 `N`（保留所有字节，符合 Fortran 语义）

### 3. 运行时：修复 I/O 分隔符 (`deepf2c/runtime/write.h`)

- 在 `write_one_default` 的 `is_char` 检测中增加 `std::string` 类型
- 在 `write_default_nospace_fp` 中增加 `std::string` 处理分支（无前导空格输出）

### 4. 生成器：修复双重转义 (`deepf2c/codegen/generator.py`)

- `_expr_str` 中多字符 CHARACTER 字面量处理：移除行 5800-5803 的重复转义，仅保留必要的 `\"` 和 `\\` 转义

## 文件变更

| 文件 | 变更 |
|------|------|
| `deepf2c/parser/parser.py` | 增加 `_param_values` 字典；`parse_parameter()` 存储 PARAMETER 值；CHARACTER 长度解析时查表 |
| `deepf2c/runtime/fortran_string.h` | 增加 4 个拼接运算符；6 个运算符改用 `N` 替代 `len_trim()` |
| `deepf2c/runtime/write.h` | `write_one_default` 识别 `std::string`；`write_default_nospace_fp` 处理 `std::string` |
| `deepf2c/codegen/generator.py` | `_expr_str` 移除多余转义 |
| `PROGRESS.md` | `fem_str_operator1` 从 build 失败移至 PASS，更新统计 |
| `docs/spec/91-fem-str-operator1.md` | 本文档 |

## 影响范围

- 所有使用 `CHARACTER*(PARAMETER)` 语法的案例将正确解析长度
- 所有使用字符串拼接（`//`）的 C++ 输出将修复尾部空格保留
- 所有连续 CHARACTER 输出的 I/O 格式将匹配 Fortran
- 多字符 CHARACTER 字面量转义不再重复

## 状态

- ✅ fem_str_operator1: PASS
- 未发现回归
