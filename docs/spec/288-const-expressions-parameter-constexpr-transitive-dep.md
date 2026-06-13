# 288. fix: const_expressions — PARAMETER constexpr 传递依赖检测

## 问题描述

`test/const_expressions.f` 中定义了多个相互依赖的 PARAMETER 常量：

```fortran
parameter(n1=2)
parameter(n2=n1*4)
parameter(n3=(n2+n1)*5)
parameter(n4=(n3-n2)**3)    ! 含 ** 运算
parameter(n5=n2*(n4+1)/2)    ! 依赖 n4
parameter(n6=n1**2)          ! 含 ** 运算
```

生成 C++ 代码时，`**` 运算转换为 `f2c::pow_int(...)` 调用（非 constexpr），因此 `n4` 不能使用 `constexpr` 声明。但 `n5` 的表达式 `n2*(n4+1)/2` 本身不含函数调用，其表达式字符串不含 `::`，导致生成器错误地使用了 `constexpr`：

```cpp
f2c_integer n4 = f2c::pow_int((n3 - n2), 3);
constexpr f2c_integer n5 = ((n2 * (n4 + 1)) / 2);  // ERROR: n4 不是 constexpr
```

编译错误：`error: the value of 'n4' is not usable in a constant expression`

同样的问题也影响到 `const_expressions_2`。

## 修改方案

在 `_emit_declaration()` 方法中，新增 `_has_non_constexpr_dep()` 方法递归检查表达式的 AST 节点，检测是否引用了非 constexpr 的 PARAMETER 变量。如果存在传递依赖，则使用普通声明而非 `constexpr`。

### 新增方法：`_has_non_constexpr_dep(node)`

递归遍历表达式 AST，查找 `Identifier` 节点是否在 `_non_constexpr_params` 集合中：

```python
def _has_non_constexpr_dep(self, node) -> bool:
    if not isinstance(node, dict):
        return False
    t = node.get("__type__")
    if t == "Identifier":
        name = node.get("name", "").lower()
        return name in self._non_constexpr_params
    elif t == "BinaryOp":
        return (self._has_non_constexpr_dep(node.get("left")) or
                self._has_non_constexpr_dep(node.get("right")))
    elif t == "UnaryOp":
        return self._has_non_constexpr_dep(node.get("operand"))
    elif t == "FunctionCall":
        for a in node.get("args", []):
            if self._has_non_constexpr_dep(a):
                return True
        return False
    elif t == "ArrayRef":
        for idx in node.get("indices", []):
            if self._has_non_constexpr_dep(idx):
                return True
        return False
    return False
```

### 修改 `_emit_declaration()` 中 PARAMETER 分支

在原有的 `::` 检测基础上，增加传递依赖检测：

```python
# 修改前（只检查 ::）：
if "::" in expr_str:
    self._emit(f"{c_type} {_safe_ident(vlow)} = {expr_str};")
else:
    self._emit(f"constexpr {c_type} {_safe_ident(vlow)} = {expr_str};")

# 修改后（增加传递依赖检测）：
if self._has_non_constexpr_dep(value):
    is_constexpr = False
elif "::" in expr_str:
    is_constexpr = False
else:
    is_constexpr = True
kw = "constexpr " if is_constexpr else ""
if not is_constexpr:
    self._non_constexpr_params.add(vlow)
self._emit(f"{kw}{c_type} {_safe_ident(vlow)} = {expr_str};")
```

新增 `_non_constexpr_params` 集合用于跟踪已发出的非 constexpr PARAMETER 名称。

## 变更文件

| 文件 | 修改 |
|------|------|
| `deepf2c/codegen/generator.py` | 新增 `_has_non_constexpr_dep()` 方法和 `_non_constexpr_params` 集合；修改 PARAMETER 分支的 constexpr 判断逻辑 |

## 测试结果

- `test/const_expressions.f`：从 ⚠ 输出不一致 (DIFF) → ✅ PASS
- `test/const_expressions_2.f`：从 ⚠ 输出不一致 (DIFF) → ✅ PASS（之前实际已损坏）
- 回归测试：`parameter`, `parameter_save`, `parameter_n`, `parameters_2`, `parameters_recursive`, `parameters_recursive_2`, `passing_const_var`, `power_2`, `const_analysis_1`, `const_analysis_2` 均 ✅ PASS
