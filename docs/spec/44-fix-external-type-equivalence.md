# 修复 EXTERNAL 函数类型推断与 EQUIVALENCE 别名类型

## 问题

在转换 NASTRAN-95 的 `mis/algpo.f` 时，生成代码存在三个类型错误：

1. **`_f2c_tmp` 临时变量类型错误** — 向外部函数传递 `TWO(I2)`（INTEGER COMMON 数组元素）时，生成的临时变量类型为 `f2c_real`（受 IMPLICIT 规则 `t` → REAL 影响），应改为 `f2c_integer`。

2. **外部函数前向声明返回类型错误** — `CORWDS` 和 `ORF` 在 Fortran 源中声明为 `INTEGER`，但生成的前向声明使用了 `f2c_real`（同样受 IMPLICIT 规则影响），与已有头文件冲突。

3. **EQUIVALENCE 别名指针类型错误** — `EQUIVALENCE (LREC(1), RREC(1))` 中 `RREC` 是 REAL 数组，但生成代码使用 `f2c_integer* rrec = lrec.data()`（从基类型 `LREC(INTEGER)` 推导），应使用 `f2c_real*` + `reinterpret_cast`。

## 修改

### `src/codegen/generator.py`

| 位置 | 修改 |
|------|------|
| `_get_arg_temp_decl()` - FunctionCall 分支 | 对于 `FunctionCall` 类型的参数（解析器无法区分的数组引用，如 `TWO(I2)`），优先检查 `_get_var_dim()` 并使用 `_infer_fortran_var_type()` 推导元素类型 |
| `_get_arg_temp_decl()` - ArrayRef 分支 | 提取容器类型元素类型；`_get_var_dim()` 有时使用 `_infer_fortran_var_type()` |
| `_emit_subroutine()` | 新增 `_unit_var_types` 收集，在 `_local_var_types` 重置后重建函数体中的 Fortran 类型声明（`INTEGER`、`REAL` 等） |
| `_infer_fortran_var_type()`（新增） | 统一类型推断方法：依次检查 COMMON 类型信息、局部变量类型、单元变量类型、Fortran 类型表、外部变量类型，最后回退到 IMPLICIT 规则 |
| `_emit_equivalence_refs()` | 修复 EQUIVALENCE 别名类型选择：不再退回到基变量类型，只使用别名自身的类型或 IMPLICIT 规则 |
| 前向声明发射 | 使用 `_infer_fortran_var_type()` 替代 IMPLICIT 规则推导返回类型 |
| `_fortran_types` 访问 | 使用 `getattr()` 防止未初始化的 `AttributeError`（`_fortran_types` 从未被赋值） |

## 影响

- 无新回归（679 PASS, 29 DIFF, 0 FAIL）
- NASTRAN-95 的 `mis/algpo` 编译通过但 benchmark 仍未通过（SSG1A 中的 FIST 问题需进一步调试）
