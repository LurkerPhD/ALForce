# MATMUL Double Complex 类型支持

## 问题描述

`test/matmul_complex.f` 使用 Fortran 内建函数 `matmul` 对 `double complex`（双精度复数）矩阵进行乘法运算。此前该案例因 convert 失败被标记为 convert 失败。

## 分析过程

### Bug 1: `total` 变量未定义

`generator.py` 的 `_emit_assignment` 方法在处理数组赋值（scalar-to-array assignment）时，计算了 `total_expr` 表达式字符串但未将其赋值给 `total` 变量。下游代码多处引用 `{total}` 导致 `UnboundLocalError`。

```
# 第 4767 行：total_expr 被计算出来
total_expr = " * ".join(total_parts) if total_parts else "1"
# 但 total 变量未赋值，下游代码如 4903 行使用 {total} 会崩溃
self._emit(f"std::copy(..., {total}, ...)")  # ← UnboundLocalError
```

### Bug 2: `f2c::fstring<N>` 类型覆盖所有变量

`_emit_declaration` 方法在行 6813 无条件执行 `self._local_var_types[vname] = f"f2c::fstring<{effective_char_len}>"`，这个赋值本应只对 CHARACTER 类型变量生效，但实际上对所有变量类型都执行了。导致非 CHARACTER 数组变量的类型被错误覆盖为 `f2c::fstring<1>`。

对于 `double complex A(2,2)` 这样的变量，类型本应是 `f2c_dcomplex`，但被覆盖后 arr2d wrapper 生成了错误的 `f2c::arr2d<f2c::fstring<1>>`，导致 C++ 编译失败。

### Bug 3: runtime `operator+=` 缺失

`f2c_dcomplex` 类型定义了 `operator+` 和 `operator*`，但没有定义 `operator+=`。`array_intrinsics.h` 中的 `matmul` 实现使用 `s += ...` 累加，对 `f2c_dcomplex` 类型无法编译。

## 修改内容

### 1. `deepf2c/codegen/generator.py`

- 第 4767 行后添加 `total = total_expr`，使下游代码能正确引用 `total` 变量
- 第 6813 行的 `_local_var_types` 赋值改为仅对 `var_type == "CHARACTER"` 执行

### 2. `deepf2c/runtime/array_intrinsics.h`

- `matmul` 模板函数中：`T s = T(0)` → `T s{}`（零初始化兼容所有类型）
- `s += a.data[...] * b.data[...]` → `s = s + a.data[...] * b.data[...]`（使用已有的 `operator+` 和 `operator=` 而非缺失的 `operator+=`）

## 影响

- **新增 PASS**: matmul_complex
- matmul_real 也因此修复（与 matmul_complex 共享相同的代码路径）
