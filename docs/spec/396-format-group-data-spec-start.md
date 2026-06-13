# fix: 格式嵌套组重复标记修复 — 处理 `(a/,(6e20.12))` 格式字符串的数据组定位

## 问题描述

`real_array_example.f` 使用了 Fortran 格式 `'(a/,(6e20.12))'`，这是一个包含字符串头 `a`、换行 `/` 和嵌套数据组 `(6e20.12)` 的格式字符串。C++ 运行时在解析该格式时，当数据值数量超过格式说明符数量（需要回绕）时，`data_spec_start` 被错误地设置为 0（包含了 `%s` 头部说明符），导致数值被用 `%s` 格式输出，结果中出现 `%s` 字面量。

**错误输出示例**（C++ 侧）：
```
smat(1,*)=
  0.110000000000E+02  ...  0.160000000000E+02
 %s
  0.180000000000E+02  ...  0.230000000000E+02
 %s
  ...
```

## 修改方案

在 `deepf2c/runtime/write.h` 中做了两处修改：

### 1. 嵌套组标记 (`fortran_format_to_printf`)

原代码仅在 `repeat > 1` 时在嵌套组前发出 `\x02` 组边界标记。对于 `repeat=1` 的嵌套组（如 `(6e20.12)`），没有标记导致运行时无法定位数据组的起始位置。

**修复**：无论 `repeat` 值大小，始终在嵌套组前发出 `\x02` 标记。

```cpp
// Before:
if (repeat > 1) {
    result += '\x02';
}

// After:
result += '\x02';
```

### 2. `data_spec_start` 计算逻辑

原代码对单组情况使用 `group_break_spec - group_width` 计算数据起始位置，当分组前有头部说明符（如 `%s`）时会越界回退到 0。

**修复**：单组情况下直接使用 `group_break_spec` 作为数据起始位置。

```cpp
// Before:
data_spec_start = group_break_spec - group_width;
if (data_spec_start < 0) data_spec_start = 0;

// After:
data_spec_start = group_break_spec;
```

## 变更文件

| 文件 | 修改内容 |
|------|----------|
| `deepf2c/runtime/write.h` | `fortran_format_to_printf()`: 嵌套组始终发出 `\x02` 标记 |
| `deepf2c/runtime/write.h` | `write_builder::parse_format()`: 单组 `data_spec_start` 直接使用 `group_break_spec` |

## 测试结果

### real_array_example（原失败案例）

```
python3 run.py --fc ifort --int8 --real8 --clean real_array_example
Phase 4: Run & compare (1 tests)
    [1/1] PASS real_array_example
```

### 回归测试

14 个现有 PASS 案例全部通过回归：

```
python3 run.py --fc ifort --int8 --real8 --clean write write_real array_example real_array_sum ...
write       ... PASS
write_real  ... PASS
array_example ... PASS
real_array_sum ... PASS
write_implied_do_1 ... PASS
write_implied_do_2 ... PASS
write_implied_do_3 ... PASS
write_implied_do_4 ... PASS
write_implied_do_5 ... PASS
write_format_with_colon ... PASS
write_fmt_double ... PASS
array_operations ... PASS
format ... PASS
equivalence ... PASS
```
