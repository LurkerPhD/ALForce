# DO循环负步长比较运算符修复

## 问题描述

`test/transfer2.f` 包含 `DO i = 64, 1, -1` 循环（递减），在转换为C++时生成的循环条件是 `i <= 1`，导致循环体一次也不执行，二进制字符串保持为空格。

### 具体表现

- Fortran输出: `Binary representation: 0100000000001001001000011111101101011010011111101101000110010111`
- C++输出: `Binary representation:                                                                 `（全空格）
- 差异原因: C++循环条件为 `for (i = 64; i <= 1; i += -1)`，因 `64 <= 1` 恒假，循环体一次不执行

## 修复方法

### 修改 `deepf2c/codegen/generator.py` — `_emit_do` 方法

在第4954行附近，原来总是使用 `<=` 作为循环比较运算符：

```python
self._emit(f"for (f2c_integer {var} = {start}; {var} <= {end}; {var} += {step}) {{")
```

现在改为：先检测步长是否为负值，然后根据结果选择 `>=`（负步长）或 `<=`（非负步长）。

```python
# Determine comparison operator: for negative steps, use >= (Fortran semantics)
step_negative = False
if isinstance(step_val, dict):
    if step_val.get("__type__") == "UnaryOp" and step_val.get("op") == "-":
        step_negative = True
    elif step_val.get("__type__") == "Literal" and isinstance(step_val.get("value"), (int, float)):
        step_negative = step_val["value"] < 0
elif isinstance(step_val, (int, float)):
    step_negative = step_val < 0
comp_op = ">=" if step_negative else "<="
```

检测逻辑覆盖三种情况：
1. AST节点为 `UnaryOp` 且运算符为 `-`（如 `-1`）
2. AST节点为 `Literal` 且值为负数（如 `-3` 直接作为字面量）
3. `step_val` 本身为数值且小于0

### Fortran语义兼容性

Fortran的DO循环使用迭代次数预计算：
```
ITER = MAX(0, (end - start + step) / step)
```

对于 `DO i = 64, 1, -1`：ITER = MAX(0, (1-64+(-1))/(-1)) = 64

使用 `for (i = start; i >= end; i += step)` 在步长为负时：
- i从start开始递减，当 i < end 时退出
- 与Fortran语义一致（步长为负时递减直到小于终值）
- 边界情况 `DO i = 1, 10, -1`（零次循环）也正确处理：`1 >= 10` 为假，循环体不执行

## 修改文件

| 文件 | 修改内容 |
|------|----------|
| `deepf2c/codegen/generator.py` | `_emit_do` 方法：增加步长符号检测，根据正负选择 `>=` 或 `<=` |

## 影响状态

- ✅ `test/transfer2.f` — PASS（原为C++编译失败，实际为输出不一致）
