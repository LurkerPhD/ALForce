# Fix: `f90_pointer_allocate` — `ASSOCIATED` Intrinsic and Deferred-Shape Array I/O

## 问题描述

`test/f90_pointer_allocate.f` 是一个 F90 测试用例，使用 `real, pointer :: p(:)` 声明指针数组，并通过 `allocate`/`deallocate` 管理内存。转化后的 C++ 代码存在两个编译错误：

1. **`associated_` 未声明**：Fortran 内建函数 `associated(p)` 用于检查指针关联状态，映射表中缺少该内建函数，代码生成器将其当作普通用户函数命名为 `associated_` 并编译失败。

2. **`(:)` 作为数组尺寸**：指针数组 `p(:)` 的维度信息 `[:]` 被传递到 `f2c::ido(1, (:), ...)` 中，产生了无效 C++ 语法。

## 修复方案

### 1. 修改文件：`deepf2c/ast_nodes.py`

在 `FORTRAN_INTRINSIC_TO_C` 映射表中添加 `ASSOCIATED` 条目：

```python
"ASSOCIATED":  "f2c::associated",
```

### 2. 修改文件：`deepf2c/runtime/intrinsics.h`

在 `namespace f2c` 中添加 `associated` 模板函数，检查 `std::vector` 是否非空以模拟 Fortran 指针关联状态：

```cpp
template<typename T>
inline f2c_logical associated(const std::vector<T>& v) {
    return f2c_logical(!v.empty() ? -1 : 0);
}
```

### 3. 修改文件：`deepf2c/codegen/generator.py`

在 `_write_item_expr` 方法中，检测变量是否有延迟形状维度 (`[":"]`)，若有则使用 `.size()` 替代 `(:)` 作为数组尺寸表达式：

```python
is_deferred = any(
    isinstance(d, list) and len(d) == 1 and d[0] == ":"
    for d in dims
)
if is_deferred:
    size_expr = f"{iname}.size()"
else:
    size_expr = self._array_size_expr(dims)
```

## 影响范围

- 仅影响使用 `ASSOCIATED` 内建函数检查 `POINTER` 或 `ALLOCATABLE` 数组关联状态的代码
- 仅影响带有延迟形状维度 (`[:]`) 的数组在 `WRITE`/`PRINT` 语句中作为裸标识符输出的场景
- 不影响其他测试用例
- 生成的 C++ 代码新增 `f2c::associated(p)` 调用和 `p.size()` 表达式
- Fortran 与 C++ 版本输出完全一致（含 `T`/`F` 逻辑值输出）
