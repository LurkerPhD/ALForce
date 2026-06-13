# 270. fix: power — PARAMETER 中 `**` 运算生成非 constexpr 函数调用导致编译失败

## 问题描述

`test/power.f` 中定义了一个 PARAMETER 常量：
```fortran
parameter(val=1.2**3.4)
```

生成 C++ 代码时，`1.2**3.4` 转换为 `f2c::pow(1.2, 3.4)`，但 PARAMETER 声明使用 `constexpr` 关键字，导致 C++ 编译失败：

```
error: call to non-‘constexpr’ function ‘f2c_real f2c::pow(f2c_real, f2c_real)’
   17 |     constexpr f2c_real val = f2c::pow(1.2, 3.4);
      |                              ~~~~~~~~^~~~~~~~~~
```

`f2c::pow` 内部调用 `std::pow`，在 C++17 中不是 `constexpr`，无法在 `constexpr` 上下文中使用。

## 修改方案

在 `deepf2c/codegen/generator.py` 的 PARAMETER 代码生成分支中，检测表达式是否包含函数调用（`::` 命名空间限定符），仅对不含函数调用的简单表达式使用 `constexpr`，否则使用普通声明。

修改位置：`_emit_declaration()` 方法中 PARAMETER 分支的通用表达式生成部分（line 8717 附近）。

```python
# 修改前：
self._emit(f"constexpr {c_type} {_safe_ident(vlow)} = {self._expr_str(value)};")

# 修改后：
expr_str = self._expr_str(value)
if "::" in expr_str:
    self._emit(f"{c_type} {_safe_ident(vlow)} = {expr_str};")
else:
    self._emit(f"constexpr {c_type} {_safe_ident(vlow)} = {expr_str};")
```

## 涉及文件

| 文件 | 修改 |
|------|------|
| `deepf2c/codegen/generator.py` | PARAMETER 代码生成中根据表达式是否含函数调用决定是否使用 `constexpr` |

## 测试结果

- `test/power.f`：从 ❌ convert失败 → ✅ PASS
- 回归测试：所有已 PASS 案例无回归（仅修改 PARAMETER 分支行为，不影响其他逻辑）
