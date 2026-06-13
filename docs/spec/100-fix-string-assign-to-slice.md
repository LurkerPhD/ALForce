# fix: string_assign_to_slice — 修复 CHARACTER 切片赋值后 list-directed 与 A 格式输出

## 问题描述

`test/string_assign_to_slice.f` 包含 CHARACTER 变量切片赋值、自赋值、以及不同类型长度的 CHARACTER 变量相互赋值，并通过 list-directed `WRITE(6,*)` 和 FORMAT `(3a)` 输出。

Fortran (ifort) 输出：
```
y
 rs
 ry
 yy
 yz
 nopqrstuvwxyz             
 abcdabcdefglmnopqrtsuvwxyz
[aB ]
```

之前的 C++ 输出：
```
 y
  rs
  ry
  yy
  yz
  nopqrstuvwxyz             
  abcdabcdefglmnopqrtsuvwxyz
[aB]
```

两个问题：
1. **list-directed 输出多出前导空格**：C++ 在每行第一个 fstring 前都加了分隔空格，但 Fortran 在换行后的第一个字符前不加分隔空格。
2. **A 格式输出缺失末尾空格**：C++ 在 `write_one_fmt` 中处理 `A` 格式（无宽度）时，自动去除了 fstring 的末尾空格。但 Fortran A 格式输出完整 CHARACTER 变量的全部字符，包括末尾空格。

## 修改方案

修改 `deepf2c/runtime/write.h` 两处：

### 1. list-directed 前导空格逻辑 (write_one_default)

原条件 `if (col_pos == 0 || !prev_char || first)` 会在第一个 item 时就输出空格分隔符。
改为 `if (!first && (col_pos == 0 || !prev_char))`：
- 不在第一个 item 前加空格（`!first`）
- 在新行开始或从非 char 类型转到 char 类型时加分隔符
- 连续 char 之间不加分隔符

### 2. A 格式输出不截断末尾空格 (write_one_fmt)

原代码对所有 A 格式都先 `while (_len > 0 && (...== ' ' ...)) _len--` 去掉末尾空格。
修改后：
- `A` 格式（无宽度）：直接输出 `_len = val.capacity()` 个字符，包括末尾空格
- `Aw` 格式（有宽度）：保留真实内容长度计算（去末尾空格），处理对齐

同时修正了 `Aw` (< 实际长度) 时的行为：取右起 w 个字符（Fortran 标准），而非左起。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/write.h` | 修复 list-directed CHARACTER 前导分隔空格逻辑 |
| `deepf2c/runtime/write.h` | 修复 A 格式输出截断末尾空格问题 |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean string_assign_to_slice
...
Phase 5 Compare: 1 PASS
```
