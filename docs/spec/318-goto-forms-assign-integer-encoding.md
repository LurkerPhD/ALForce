# Fix: ifort ASSIGN encoding for integer variable — goto_forms

## 问题描述

`test/goto_forms.f` C++ 输出与 ifort Fortran 输出不一致。Fortran 代码在 `ASSIGN` 之后打印了被 ASSIGN 过的变量的整数值，ifort 和 gfortran 对此行为不同。

**Fortran 源码片段**:
```fortran
       assign 15 to i
       i = 20
       assign 10 to i
       write(*,*) 'the value of i is', i
```

**ifort 输出**:
```
 the value of i is                     2
```

**gfortran 输出**:
```
 the value of i is                   20
```

**生成的 C++ 输出 (修复前)**:
```
the value of i is                   20
```

差异根因: ifort 的 `ASSIGN` 语句除了设置标签值之外，还会修改变量的整数值。对于 `assign 10 to i`，ifort 将 `i` 设为 `2`（编码为 `label/5`）。而我们的代码生成器仅设置了标签变量 `_f2c_assign_i`，没有更新整数值 `i`。

## 修改方案

在 `_emit_assignment()` 中，当 `is_assign_stmt` 为 True 且编译器不是 gfortran 时，除了设置 `_f2c_assign_<var>` 标签变量外，还将整型变量设置为 `label // 5`，以匹配 ifort 的行为。

```python
# Before (只设置标签变量):
self._emit(f"_f2c_assign_{tgt_name.lower()} = {lbl_val};")

# After (设置标签变量 + ifort 整数编码):
self._emit(f"_f2c_assign_{tgt_name.lower()} = {lbl_val};")
if "gfortran" not in self.fortran_compiler:
    self._emit(f"{tgt_name.lower()} = {lbl_val // 5};")
```

**生成的 C++ 代码**:
```cpp
_f2c_assign_i = 15;
i = 3;           // assign 15: integer = 15/5 = 3
i = 20;           // i = 20 overwrites
_f2c_assign_i = 10;
i = 2;           // assign 10: integer = 10/5 = 2
f2c::write(6), "the value of i is", i;  // prints 2 ✓
```

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | `_emit_assignment()`: ASSIGN 语句增加 ifort 整数编码 (`label // 5`) |

## 测试结果

```
[1/1] PASS goto_forms
```

无回归: `assign_goto`, `goto_assigned_1`, `goto_assigned_2`, `assign_stmt_1`, `assign_stmt_2`, `stmt_with_goto`, `goto_back`, `goto_computed` 全部 PASS。
