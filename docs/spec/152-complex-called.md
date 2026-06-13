# `complex_called` PASS：复数子程序参数传递与运算（修复 UTF-8 列宽计算）

## 问题描述

`test/complex_called.f` 测试 Fortran 复数变量作为子程序参数传递，以及在子程序内部进行复数加减运算。

`python3 run.py --int8 --real8 --clean complex_called` 在 ifort 模式下输出 **DIFF**：

```
Fortran                        │ C++
─────────────────────────────── │ ─────────────────────────────────
 主程序中初始复数:  (2.00...) │ 主程序中初始复数:  (2.00...)
 子程序中接收的复数:  (2.00...) │ 子程序中接收的复数:
  (后续行错位)                  │ (2.00000000000000,3.00000000000000)
```

C++ 输出的复数出现在**换行后**，导致与 ifort 基准逐行对比失败。

## 原因分析

`write.h` 中列表导向输出的列宽换行机制（`line_width = 80` for ifort）使用 `strlen()` 计算字符串占据的列数。当字符串包含中文等 UTF-8 多字节字符时，`strlen` 统计的是**字节数**而非**字符数**，导致列数被高估：

| 字符串 | 字符数 (Fortran) | 字节数 (strlen) |
|--------|------------------|-----------------|
| `" 子程序中接收的复数: "` | 13 | 30 |

`col_pos += 30 + 54(complex) = 84 > 80` → 触发换行，但 Fortran 中 `13 + 54 = 67 < 80`，无需换行。

## 修改方案

在 `write.h` 中添加 `utf8_char_count()` 辅助函数，统计 UTF-8 字符串的**字符数**（跳过 `10xxxxxx` 续字节），替换 `strlen` 用于 `col_pos` 计算：

```cpp
// Returns the number of Unicode code points (characters) in a null-terminated
// UTF-8 string. Skips continuation bytes (0x80-0xBF) to count only leading bytes.
inline int utf8_char_count(const char* s) {
    int count = 0;
    for (const char* p = s; *p; ++p) {
        if ((static_cast<unsigned char>(*p) & 0xC0) != 0x80) ++count;
    }
    return count;
}
```

同时在 `write_one_default()` 的 `col_pos` 更新中正确计入 `write_default_fp` 添加的**前导空格**（`+1`）。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/write.h` | 添加 `utf8_char_count()` 函数；更新 `col_pos` 计算使用字符数而非字节数 |

## 测试结果

- `complex_called`：从 **DIFF** → **PASS**（ifort + gfortran 均通过）
- 回归验证：`add_reals`、`write`、`real_array_sum`、`complex_basic` 均 PASS，无回归
