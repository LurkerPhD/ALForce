# sf.f — PARAMETER作为constexpr传递时const_cast修复

## 问题

`test/sf.f` 包含Fortran PARAMETER常量（如 `n_scatt`、`n_refl`），这些常量通过引用传递给子程序（`call sf(..., n_scatt, ..., n_refl, ...)`）。

在C++生成代码中，PARAMETER被声明为 `constexpr` 类型，取地址时得到 `const void*`。但子程序 `SF` 的参数类型为 `void*`，导致编译错误：

```
error: invalid conversion from 'const void*' to 'void*' [-fpermissive]
```

## 修复方案

### 代码生成器修改 (`codegen/generator.py`)

1. **新增 `_parameter_vars` 集合**：在 `CppGenerator.__init__` 中初始化，用于追踪所有PARAMETER变量名。

2. **PARAMETER声明时记录类型**：在 `_emit_variable_decl` 中为所有PARAMETER变量（包括 CHARACTER、HOLLERITH、普通类型）添加：
   - `self._local_var_types[vlow] = c_type` — 保存变量类型
   - `self._parameter_vars.add(vlow)` — 标记为PARAMETER

3. **调用处使用 const_cast**：在 `_emit_call` 中，当参数是PARAMETER变量时，使用 `const_cast` 去除常量性：
   ```cpp
   SF(const_cast<f2c_integer*>(&n_scatt), ..., const_cast<f2c_integer*>(&n_refl), ...);
   ```

### 原理

Fortran中PARAMETER命名常量可以按引用传递给子程序（子程序不修改它），这是合法的Fortran用法。C++的 `constexpr` 变量取地址得到 `const T*`，与 `void*` 不兼容。使用 `const_cast` 是AIB兼容性层最简洁的解决方案。

## 变更文件

| 文件 | 变更内容 |
|------|----------|
| `codegen/generator.py` | 添加 `_parameter_vars` 追踪 + `const_cast` 调用处处理 |

## 影响

- **新增PASS**: `test/sf.f`（原C++编译失败）
- **风险**: 低 — 仅影响PARAMETER变量作为子程序参数传递的情况，无其他副作用
