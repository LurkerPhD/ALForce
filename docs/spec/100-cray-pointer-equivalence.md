# cray_pointer_equivalence: Cray pointer EQUIVALENCE of local arrays

## 问题描述

测试用例 `test/cray_pointer_equivalence.f` 在 DIFF 模式下输出不一致（原为 convert 失败）。Fortran 代码同时使用了 Cray POINTER 语句和 EQUIVALENCE 语句对两个本地数组 `a1` 和 `a2` 共享内存：

```fortran
real a1(4), a2(4)
equivalence (a1(1), a2(1))
pointer (raw_ptr, pointee)
pointer (p, ptee)
```

C++ 版本运行时出现段错误（SIGSEGV），输出完全不一致。

## 原因分析

### 问题一：Cray 指针变量地址截断

`f2c::loc(arr)` 返回 `int64_t`（64 位地址），但 Cray 指针变量（如 `raw_ptr`）被声明为 `f2c_integer`。在默认情况下 `f2c_integer` 是 `int32_t`，导致 64 位地址被截断为 32 位，再转回指针时得到无效地址，触发段错误。

**Fortran 侧**也需要 `-fdefault-integer-8`（即 `--int8` 标志）才能正常工作，因为 gfortran 的 Cray 指针实现需要 8 字节整数来保存 64 位地址。

### 问题二：本地数组间的 EQUIVALENCE 未实现

`_collect_equivalence_info()` 方法仅处理 COMMON 变量参与的 EQUIVALENCE，当两个本地数组（如 `a1` 和 `a2`）之间 EQUIVALENCE 时，该信息被忽略。生成的 C++ 代码中两者作为独立数组声明，不共享内存，导致赋值到 `a2` 的元素不被 `a1` 反映，输出不同。

## 修改内容

### `deepf2c/runtime/common.h`

在类型别名定义中添加指针大小的整数类型：

```cpp
using f2c_ptr_int = intptr_t;     // Pointer-sized integer (for Cray pointers, LOC())
```

### `deepf2c/runtime/intrinsics.h`

将 `loc()` 和 `fortran_malloc()` 的返回值类型从 `int64_t` 改为 `f2c_ptr_int`，移除不必要的 `static_cast` 中介：

```cpp
// 修改前
inline int64_t loc(T& x) {
    return static_cast<int64_t>(reinterpret_cast<uintptr_t>(&x));
}

// 修改后
template<typename T>
inline f2c_ptr_int loc(T& x) {
    return reinterpret_cast<f2c_ptr_int>(&x);
}
```

同时修改 `fortran_malloc()` 的签名和实现。

### `deepf2c/codegen/generator.py`

#### 1. Cray 指针变量声明类型

`_emit_pointer_stmt()` 中将 Cray 指针变量的声明类型从 `f2c_integer` 改为 `f2c_ptr_int`：

```python
# 修改前
self._emit(f"f2c_integer {_safe_ident(ptr_name)};")
self._local_var_types[ptr_name] = "f2c_integer"

# 修改后
self._emit(f"f2c_ptr_int {_safe_ident(ptr_name)};")
self._local_var_types[ptr_name] = "f2c_ptr_int"
```

同时更新子过程参数的 Cray 指针变量类型（第 2984 行附近）和 COMMON 变量相关的 reinterpret_cast（第 6520 行）：

```python
# Cray pointer parameters
ptype = "f2c_ptr_int"  # 原为 "f2c_integer"

# COMMON pointer init
reinterpret_cast<f2c_ptr_int*>(...)  # 原为 reinterpret_cast<f2c_integer*>(...)
```

#### 2. 本地数组 EQUIVALENCE 支持

`_collect_equivalence_info()`：当 EQUIVALENCE 组中没有 COMMON 变量时，选取组内第一个有下标的变量作为基准（base），其他变量作为别名映射到基准变量。

`_emit_equivalence_refs()`：新增第三个参数 `common_names`。根据别名和基准变量的维度信息判断：
- **COMMON 变量**：保持原逻辑，生成标量引用（`f2c_real& alias = common_arr[0];`）
- **本地数组间**：生成指针别名（`f2c_real* a2 = a1;`），并将别名变量的维度注册到 `_declared_dims`，保证 `_write_item_expr` 能将其扩展为 `f2c::ido` 循环
- **本地标量间**：生成标量引用（`f2c_real& alias = base;`）

## 测试验证

此测试需要 `--int8 --real8` 标志（因为 gfortran 的 Cray 指针需要 8 字节整数保存 64 位地址）：

```bash
python3 run.py cray_pointer_equivalence --int8 --real8 --clean
```

- 无 `--int8` 时：Fortran 自身段错误，输出为空文件，C++ 侧 DIFF（预期行为）
- 有 `--int8 --real8` 时：PASS，输出一致

## 影响范围

- `f2c_ptr_int` 类型对所有使用 Cray 指针或 LOC() 的测试有影响（均需要 `--int8` 标志）
- EQUIVALENCE 扩展只影响本地数组间 EQUIVALENCE 的测试
- COMMON 变量相关的 EQUIVALENCE 行为完全不变
- 所有其他已有 PASS 测试不受影响

## 状态

- ✅ `cray_pointer_equivalence` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
