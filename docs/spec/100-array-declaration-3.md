# fix: array_declaration_3 — 支持 Assumed-Size 数组的行包装与 UTF-8 列位计算修正

## 问题描述

`test/array_declaration_3.f` 中函数 `func1` 使用 assumed-size 数组 `integer a(2, *)` 作为虚参，并在 `PRINT*` 列表中混合输出中文字符串、整型和逗号字符。编译出的 C++ 版本输出未发生正确的行包装，导致 DIFF。

Fortran 输出（ifort）将每个 PRINT 语句分为两行：
```
 a元素                     1 ,                     1 的值为：
                   -87
```

C++ 输出将所有内容合并为一行：
```
 a元素                     1 ,                     1 的值为：                   -87
```

## 修改方案

问题根因在 `deepf2c/runtime/write.h` 的 `write_one_default` 函数中列位计算使用了 UTF-8 字符计数（`utf8_char_count`），但 Fortran 运行时逐字节处理字符（不识 UTF-8 多字节序列）。中文字符（如"元素"）在 UTF-8 中占 6 字节，Fortran 视为 6 字符，C++ 仅计 2 字符，导致列位估算偏小，行包装判断不触发。

修改内容：

1. **`const char*` 的 `est` 估算**：从固定值 `2` 改为 `strlen(val) + 1`（字节数 + 前导空格）
2. **`std::string` 的 `est` 估算**：从固定值 `2` 改为 `val.size() + 1`
3. **`f2c_integer` 在 `-i8` 下的 `est`**：增加 `#ifdef F2C_INTEGER_IS_I8` 分支，`est = 22`（匹配 `" %21ld"` 的实际宽度 22 字节）
4. **列位更新 (`col_pos`)**: 将 `utf8_char_count(s)` 替换为 `strlen(s)`，使用字节数而非 UTF-8 字符数

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/runtime/write.h` | `write_one_default` 中 est 估算和 col_pos 更新改用字节计数 |
| `docs/spec/100-array-declaration-3.md` | 本文档 |

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean array_declaration_3
  ...
  Phase 4: Run & compare (1 tests)
      [1/1] PASS array_declaration_3
  Overall: 1 PASS
```
