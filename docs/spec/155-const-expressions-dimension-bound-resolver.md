# 修复 const_expressions.f 的 PARAMETER 维度边界解析

## 问题描述

`test/const_expressions.f` 在 convert 阶段失败，错误为：

```
ValueError: invalid literal for int() with base 10: 'n1'
```

在 `codegen/generator.py` 的 `_emit_declaration` 方法中，处理数组维度边界时，直接调用 `int(d[0])` 将字符串转换为整数，但当边界是 PARAMETER 名称（如 `n1`）或表达式（如 `n2-5`）时，`int()` 抛出 ValueError。

### 受影响的声明

```
parameter(n1=2, n2=n1*4, n3=(n2+n1)*5, n4=(n3-n2)**3, n5=n2*(n4+1)/2, n6=n1**2)
dimension nums1(n2-5, n3-48)
dimension nums2(n1:2, -1:1)
dimension nums3(n6)
```

### 根因分析

1. **维度边界未解析**：生成器尝试在转译时计算数组大小，但对 PARAMETER 名称和表达式没有解析机制
2. **多D数组展开优先级错误**：`n2-5 * n3-48` 因运算符优先级被解析为 `n2 - (5*n3) - 48`
3. **`pow_int` 非 constexpr**：PARAMETER 表达式中的 `**` 运算符生成 `f2c::pow_int()` 调用，但该函数不是 `constexpr`，导致 C++ 编译失败

## 修改方案

### 1. `codegen/generator.py` — 新增参数解析方法

- **`_collect_param_values(body)`**: 扫描 AST body 收集 PARAMETER 常量值，递归解析表达式链（如 `n2 → n1*4 → 2*4 → 8`）
  - 支持 `+`, `-`, `*`, `/`, `**` 运算符
  - 通过迭代收敛处理依赖链（如 `n2` 依赖 `n1`）
- **`_resolve_dim_bound(bound, param_values)`**: 将维度边界解析为整数或 C++ 表达式字符串
  - 对整数直接返回
  - 对字符串先尝试解析为整数文字，再尝试 PARAMETER 名称查找
  - 无法解析时返回 C++ 表达式字符串

### 2. `codegen/generator.py` — 修改维度处理代码

在 `_emit_program`, `_emit_subroutine`, `_emit_function` 中收集 `self._param_values`

修改 `_emit_declaration` 中所有维度处理路径：

| 路径 | 修改前 | 修改后 |
|------|--------|--------|
| 显式边界 | `int(d[1]) - int(d[0]) + 1` | 通过 `_resolve_dim_bound` 解析，或生成 `(upper) - (lower) + 1` |
| 单元素边界 | `str(val).lower()` | 先尝试 PARAMETER 解析，成功用整数，失败用表达式 |
| 多D展开 | `" * ".join(dim_strs)` | `" * ".join(f"({s})" for s in dim_strs)` — 括号保护优先级 |
| `_compute_total_size` | `int()` 直接转换 | 用 `_resolve_dim_bound` |
| DATA 语句 size | `int()` 直接转换（3处） | 用 `_resolve_dim_bound` |

### 3. `runtime/intrinsics.h` — `pow_int` 改为 constexpr

```cpp
// 修改前
template<typename T> inline T pow_int(T x, f2c_integer m) { ... }

// 修改后
template<typename T> inline constexpr T pow_int(T x, f2c_integer m) { ... }
```

C++14 允许 constexpr 函数中的循环，因此 `pow_int` 的现有实现可直接添加 `constexpr`。

## 文件变更

| 文件 | 修改类型 | 说明 |
|------|----------|------|
| `codegen/generator.py` | 新增方法 | `_collect_param_values()`, `_resolve_dim_bound()` |
| `codegen/generator.py` | 修改方法 | `_compute_total_size()`, `_emit_declaration()` (4处维度路径) |
| `codegen/generator.py` | 添加调用 | `_emit_program()`, `_emit_subroutine()`, `_emit_function()` — 收集 `_param_values` |
| `runtime/intrinsics.h` | 添加 constexpr | `pow_int` 模板函数 |
| `docs/spec/155-const-expressions-dimension-bound-resolver.md` | 新增 | 本文件 |

## 影响范围

- ✅ `const_expressions.f` — 从 convert 失败 → PASS
- ✅ `dim_with_parameter`, `parameter`, `parameter_0x`, `const_expressions_2` — 保持 PASS
- ✅ `add_reals`, `common_0` — 保持 PASS
- ✅ `dimensions`, `param_with_bracket` — 保持 PASS
- ⚠ 对使用表达式维度边界（如 `dimension a(n+1)`）的 case：现在可以正确生成带括号的 C++ 表达式
- ⚠ 对 PARAMETER 表达式中的 `**` 运算符：现在使用 `constexpr pow_int`，可编译通过
