# Fix: `cray_f90_pointer_mix` — Cray Pointer + F90 POINTER Mixed Usage

## 问题描述

`test/cray_f90_pointer_mix.f90` 是一个混合使用 Cray 指针和 F90 POINTER 的测试用例。它演示了两种指针系统的互操作：
- Cray 指针 (`pointer (cptr, cpointee)`) 通过 `loc()` 获取目标地址
- F90 POINTER (`real, pointer :: f90_ptr_arr(:)`) 通过 `=>` 指向目标

转化后的 C++ 代码存在以下问题：

1. **F90 POINTER 数组使用 `std::vector` 并调用 `assign()` 复制数据**：`f90_ptr_arr => static_data` 生成为 `f90_ptr_arr.assign(&static_data[0], ...)`，这创建了数据的**副本**而非别名。在 Fortran 中，`=>` 是别名操作——通过 Cray 指针对 `static_data` 的修改应能通过 `f90_ptr_arr` 可见。

2. **`f2c::loc()` 返回类型为 `f2c_integer`**：`f2c_integer` 在 32 位模式下是 `int32_t`，而 `integer*8`（Cray 指针变量）始终是 64 位。`loc()` 将 64 位地址截断为 32 位，导致段错误。

3. **`f2c::ptr_array` 缺少 `resize()`、`clear()`、`shrink_to_fit()` 方法**：这些方法被其他 F90 POINTER 测试用例（如 `f90_pointer_allocate`）使用。

4. **`f2c::associated()` 缺少 `ptr_array` 重载**：F90 POINTER 数组需要 `associated(p)` 检查。

## 修复方案

### 1. 新增文件：`deepf2c/runtime/f2c_ptr_array.h`

创建 `f2c::ptr_array<T>` 运行时类，作为非拥有视图包装 F90 POINTER 数组语义：

```cpp
template<typename T>
struct ptr_array {
    T* data_ = nullptr;
    std::size_t size_ = 0;

    // 别名操作：指向目标数据（不复制）
    void assign(T* first, T* last) { data_ = first; size_ = last - first; }

    // ALLOCATE：分配堆内存
    void resize(std::size_t n) { data_ = new (std::nothrow) T[n](); size_ = data_ ? n : 0; }

    // DEALLOCATE：释放内存
    void deallocate() { delete[] data_; data_ = nullptr; size_ = 0; }

    void clear() { data_ = nullptr; size_ = 0; }
    void shrink_to_fit() {}

    T* data() { return data_; }
    std::size_t size() const { return size_; }
    T& operator[](std::size_t i) { return data_[i]; }
};
```

支持两种模式：
- **拥有模式（ALLOCATE）**：`resize()` 分配堆内存
- **别名模式（=>）**：`assign()` 存储指向目标数据的指针

### 2. 修改文件：`deepf2c/runtime/common.h`

在 `f2c_data.h` 后添加 `#include "f2c_ptr_array.h"`。

### 3. 修改文件：`deepf2c/runtime/write.h`

在 `std::vector` 的 `operator,` 处理之后，添加针对 `f2c::ptr_array<T>` 的 `operator,` 重载以支持直接写操作。

### 4. 修改文件：`deepf2c/runtime/intrinsics.h`

**a)** 添加 `associated()` 重载：

```cpp
template<typename T>
inline f2c_logical associated(const f2c::ptr_array<T>& p) {
    return f2c_logical(p.data() != nullptr ? -1 : 0);
}
```

**b)** 修改 `loc()` 和 `fortran_malloc()`/`fortran_free()` 返回类型从 `f2c_integer` 改为 `int64_t`：
- `loc()` 在 x86_64 上总是返回 64 位地址，不应被 `f2c_integer`（32 位模式下为 `int32_t`）截断
- `fortran_malloc()`/`fortran_free()` 同样处理 64 位地址

### 5. 修改文件：`deepf2c/codegen/generator.py`

**a)** 在变量声明中（`_emit_variable_decl`），将 F90 POINTER 数组从 `std::vector<T>` 改为 `f2c::ptr_array<T>`：

```python
# 原代码（ALLOCATABLE 或指针数组都用 vector）：
if is_allocatable or is_deferred:
    self._emit(f"std::vector<{type_str}> {_safe_ident(vname)};")

# 新代码（ALLOCATABLE 用 vector，POINTER 用 ptr_array）：
if is_allocatable:
    self._emit(f"std::vector<{type_str}> {_safe_ident(vname)};")
elif is_deferred and is_pointer:
    self._emit(f"f2c::ptr_array<{type_str}> {_safe_ident(vname)};")
elif is_deferred:
    self._emit(f"std::vector<{type_str}> {_safe_ident(vname)};")
```

**b)** 在 `_emit_nullify` 中，为 F90 POINTER 数组添加特殊处理（`p = {}` 而非 `p.clear(); p.shrink_to_fit();`），因为 `ptr_array` 的 `clear()` 仅重置指针和大小。

### 6. 修改文件：`deepf2c/runtime/f2c_ptr_array.h`

更新为同时支持 `resize()`、`deallocate()`、`clear()`、`shrink_to_fit()` 方法。

## 影响范围

- 新增 `f2c::ptr_array` 运行时类型，用于替代 POINTER 数组的 `std::vector`
- `loc()` 返回值类型变更：`f2c_integer` → `int64_t`，影响所有使用 Cray 指针 `loc()` 的测试
- 修复测试：`cray_f90_pointer_mix`、`f90_pointer_allocate`、`f90_pointer_deallocate`、`f90_pointer_nullify`、`pointer_target`、`cray_pointer4`
- ALLOCATABLE 数组仍使用 `std::vector`，不受影响
- 不改变 PROGRESS.md 结构
