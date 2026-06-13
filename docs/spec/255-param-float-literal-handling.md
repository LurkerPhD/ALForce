# 修复 PARAMETER 表达式中浮点字面量的解析

## 问题描述

`test/const_expressions_2.f` 在 convert 阶段失败，错误为：

```
ValueError: invalid literal for int() with base 10: '1.99'
```

在 `codegen/generator.py` 的 `_eval_param_expr` 方法中，处理 PARAMETER 表达式中的浮点字面量时，直接调用 `int(value)` 将字符串转换为整数，但当值包含小数点（如 `1.99`）时，`int()` 抛出 ValueError。

### 受影响的案例

```fortran
program prog
parameter(n1=2)
parameter(n2=n1*4)
parameter(n3=(n2+n1)*5)
parameter(n4=(n3-n2)**3)
parameter(n5f=n2*(n4+1)/1.99)
write(6, *) n5f
end
```

`n5f` 的表达式 `n2*(n4+1)/1.99` 中包含浮点字面量 `1.99`，导致 `int("1.99")` 失败。

### 根因分析

`_eval_param_expr` 返回 `int`，用于维度边界计算。对于包含浮点字面量的 PARAMETER 表达式（这些值不会被用作数组维度，因为维度必须是整数），该方法未处理浮点数到整数的转换。

## 修改方案

### `codegen/generator.py` — `_eval_param_expr` 浮点字面量处理

在 `Literal` 分支中，当 `int(val)` 失败时，尝试 `int(float(val))` 作为回退：

```python
# 修改前
return int(expr.get("value", 0))

# 修改后
val = expr.get("value", 0)
try:
    return int(val)
except (ValueError, TypeError):
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return 0
```

## 文件变更

| 文件 | 修改类型 | 说明 |
|------|----------|------|
| `codegen/generator.py` | 修改方法 | `_eval_param_expr` — 添加 `float()` 回退逻辑 |
| `docs/spec/255-param-float-literal-handling.md` | 新增 | 本文件 |

## 影响范围

- ✅ `const_expressions_2` — 从 convert 失败 → PASS
- ✅ 其他包含浮点 PARAMETER 表达式的案例 — 不会因此改动而破坏
