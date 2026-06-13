# fix: write_format — fix format reversion with repeat groups and trailing text

## 问题描述

`test/write_format.f` 包含大量 Fortran format I/O 测试：
- `exercise_misc`：简单和嵌套格式的 write（`(i3)`, `(f6.2)`, `(2(i3,1x,f6.2))` 等）
- `exercise_wrap`：格式回退（format reversion）的各种嵌套情况（`((i2,i3))`, `((2i2,(3i2)))` 等）
- `exercise_logical`：逻辑类型 L 格式输出
- `exercise_complex`：复杂嵌套格式 + 隐式 DO
- `exercise_escape_string_literal`：转义字符串
- `exercise_string_slice_one_implied`：字符串切片

主要问题：格式回退（format reversion）时，尾部文本（trailing literal text）没有被正确输出到当前记录的末尾。例如：

```fortran
write(6, "(i2,i3,'_')") 1,2,3
```

Fortran 期望输出：
```
 1  2_
 3
```

C++ 实际输出（修复前）：
```
 1  2
 3_
```

## 修改方案

### 1. 修复格式回退时尾部文本输出

在 `write_one_fmt` 的格式回退分支中，在输出换行符之前先输出 `trailing` 文本。

**`deepf2c/runtime/write.h`**：
- `write_builder::write_one_fmt` 的 wrap-around 分支：输出 `trailing` 文本后再输出 `\n`
- 添加 `trailing_emitted` 标志和 `ever_wrapped` 标志，避免析构函数重复输出

### 2. 添加组边界标记（`\x02`）实现正确的格式回退

对于包含重复次数 > 1 的组（如 `2(i2,i3,'_')`），在格式化输出中插入 `\x02` 标记作为组迭代边界。

**`fortran_format_to_printf`**：
- 在重复组的每个迭代之间插入 `\x02` 标记
- 在重复组的第一个迭代之前插入 `\x02` 标记

**`write_one_fmt` 的解析逻辑**：
- 在格式解析时识别 `\x02` 标记，记录 `group_break_spec` 和 `group_break2_spec`
- 根据组边界计算正确的 `data_spec_start`（格式回退起始位置）
- 支持在组感知格式下的尾部文本输出：
  - 有组标记：当最后一个组迭代完成时输出尾部文本
  - 无组标记：当最后一个 pass 消耗完所有 data spec 时输出尾部文本

### 3. 修复示例

修复前 `(i2,i3,'_')` 输出 ` 1  2\n 3_`，修复后输出 ` 1  2_\n 3`。
修复前 `(2(i2,i3,'_'))` 输出 ` 1  2\n_ 3  4`，修复后输出 ` 1  2_ 3  4_\n 5  6_`。
修复前 `(i4,2(i2,i3,'_'))` 输出 `  -1 1  2_ 3  4_\n   5 6_`，修复后输出 `  -1 1  2_ 3  4_\n 5  6_`。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/write.h` | 添加组边界标记（`\x02`）、组边界跟踪、修复格式回退的尾部文本输出逻辑 |
| `docs/spec/353-write-format-fix.md` | 新增本文档 |

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean write_format
...
[1/1] DIFF write_format  (still some remaining diffs)
```

剩余差异：复杂嵌套组格式（如 `((i2,i3))` 的多层括号）的回退行为；`exercise_complex` 的复杂格式输出；转义字符串中的 tab 字符处理。
