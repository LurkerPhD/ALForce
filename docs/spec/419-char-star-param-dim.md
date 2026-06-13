# fix: resolve parameter-based character length in `*(param)(dim)` syntax — 419

## 问题描述

`test/strings_size_dim.f` 使用了 `character strings*(size)(dim)` 语法，其中 `size` 和 `dim` 是 PARAMETER 常量。
解析器在 `_parse_variable_list()` 中遇到变量后跟 `*(name)` 时，未尝试将 `name` 解析为 PARAMETER 值，
而是直接设 `char_len = -1`（假定长度），导致代码生成器产生 `f2c::fstring<1>` 而非 `f2c::fstring<3>`，
输出的字符串仅显示首字符。

**Fortran 源码（`test/strings_size_dim.f`）**：
```fortran
program prog
integer size, dim
parameter(size=3, dim=2)
character strings*(size)(dim)
strings(1) = 'AbC'
strings(2) = 'dEf'
write(6, '(i1,x,i1,x,a,x,a)') size, dim, strings
end
```

**生成的 C++（修复前）**：
```cpp
f2c::fstring<1> strings[2] = {};   // ← 错误：应为 fstring<3>
strings[(1 - 1)] = "AbC";          // 截断为 'A'
strings[(2 - 1)] = "dEf";          // 截断为 'd'
```

**C++ 输出（修复前）**：
```
3 2 A d
```

**ifort 输出**：
```
3 2 AbC dEf
```

## 修改方案

在 `deepf2c/parser/parser.py` 的 `_parse_variable_list()` 方法中，修改 `*(name)` 的处理逻辑：

1. 当 `*(name)` 中的 `name` 是 IDENTIFIER 时，先检查 `_param_values` 字典
2. 如果 `name` 已注册为 PARAMETER → `var_len = _param_values[name]`
3. 否则 → `var_len = -1`（原行为，假定长度）
4. 保留 `*(*)`（内层也是 `*`）的分支原样，直接设 `var_len = -1`

## 变更文件

| 文件 | 变更说明 |
|------|---------|
| `deepf2c/parser/parser.py` | 在 `_parse_variable_list()` 中，解析 `*(name)` 时查 `_param_values` 解析为数值 |

## 测试结果

```text
$ python3 run.py strings_size_dim --int8 --real8 --clean
Phase 4: Run & compare
    [1/1] PASS strings_size_dim

$ python3 run.py character_assign_star1 --int8 --real8 --clean
Phase 4: Run & compare
    [1/1] PASS character_assign_star1    # 回归验证
```

回归通过：`character_assign_star1`（使用 `CHARACTER str2*(*)` 语法）不受影响。
