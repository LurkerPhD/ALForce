# fix: resolve compound PARAMETER expressions for character length — 420

## 问题描述

`test/strings_size_dim_data.f` 使用了 `character strings*(size)(dim)` 语法，其中 `size` 和 `dim` 由复合表达式定义：`parameter(dim=base-2, size=base-1)`，`base` 也是 PARAMETER（`parameter(base=4)`）。

解析器的 `parse_parameter()` 方法仅将简单整数 Literal 存入 `_param_values` 字典（第 1903 行：`isinstance(value, Literal) and value.lit_type == "INTEGER"`），遇到 `BinaryOp` 节点（如 `base-1`）时直接跳过，未递归求值。

导致 `strings*(size)(dim)` 中 `size` 无法解析，`var_len = -1` → 代码生成器产生 `f2c::fstring<1>` 而非 `f2c::fstring<3>`，输出仅显示首字符。

**Fortran 源码（`test/strings_size_dim_data.f`）**：
```fortran
program prog
integer base, size, dim
parameter(base=4)
parameter(dim=base-2, size=base-1)
character strings*(size)(dim)
data strings /'aBc', 'DeF'/
write(6, '(i1,x,i1,x,a,x,a)') size, dim, strings
end
```

**生成的 C++（修复前）**：
```cpp
f2c::fstring<1> strings[2] = {"aBc", "DeF"};   // ← 错误：应为 fstring<3>
```

**C++ 输出（修复前）**：
```
3 2 a D            ← 字符串被截断为首字符
```

**ifort 输出**：
```
3 2 aBc DeF
```

## 修改方案

1. 在 `FortranParser` 类中新增 `_eval_param_expr(self, expr)` 方法，递归求值 PARAMETER 表达式
2. 支持 `Literal`（整数）、`Identifier`（查 `_param_values`）、`BinaryOp`（`+`, `-`, `*`, `/`）、`UnaryOp`（`-`）
3. 在 `parse_parameter()` 中，当 value 非简单 Literal 时，尝试 `_eval_param_expr` 求值并存入 `_param_values`

## 变更文件

| 文件 | 变更说明 |
|------|---------|
| `deepf2c/parser/parser.py` | 新增 `_eval_param_expr()` 递归求值方法；`parse_parameter()` 对非 Literal 的 PARAMETER 值尝试递归求值 |

## 测试结果

```text
$ python3 run.py --fc ifort --int8 --real8 --clean strings_size_dim_data
Phase 4: Run & compare
    [1/1] PASS strings_size_dim_data

$ python3 run.py --fc ifort --int8 --real8 --clean add_reals
Phase 4: Run & compare
    [1/1] PASS add_reals      # 回归验证

$ python3 run.py --fc ifort --int8 --real8 --clean array_ops
Phase 4: Run & compare
    [1/1] PASS array_ops      # 回归验证
```

回归通过：`strings_size_dim`（已 PASS）和 `add_reals`、`array_ops`（已 PASS）不受影响。
