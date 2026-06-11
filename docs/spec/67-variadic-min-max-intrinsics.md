# 修复多参数 DMIN1/DMAX1/MIN0/MAX0 等 Fortran 极值函数生成问题

## 问题描述

`test/dmaxANDdmint.f` 使用 `DMIN1(CUT(1), X1, X2)` — 3 个参数的 DMIN1 调用。生成 C++ 代码输出：

```cpp
xmint[(1 - 1)] = std::min({cut[(1 - 1)], x1, x2});
```

`std::min` 的 initializer_list 重载在 GCC 13 中存在于 `<algorithm>`，但由于 `cut[(1 - 1)]` 的类型是 `f2c::data_var<f2c_r8>` 而非 `f2c_r8`，模板实参推导无法统一 `initializer_list<T>` 的元素类型，导致编译失败。

## 修复方案

三处联动修改：

### 1. `ast_nodes.py` — 修改固有函数映射

将所有 `std::min`/`std::max` 的映射改为 `f2c::` 命名空间中的对应函数，利用 runtime 中已有的非模板重载（支持 `data_var<T>` 的隐式转换）和新增的可变参数重载。

| 原映射 | 新映射 |
|--------|--------|
| `std::min` | `f2c::min_double` (通用 MIN) |
| `std::max` | `f2c::max_double` (通用 MAX) |
| `MIN0/MIN1/AMIN0/AMIN1/DMIN1` | `f2c::min0/min1/amin0/amin1/dmin1` |
| `MAX0/MAX1/AMAX0/AMAX1/DMAX1` | `f2c::max0/max1/amax0/amax1/dmax1` |

### 2. `intrinsics.h` — 新增可变参数模板重载

为每个极值函数家族添加 3+ 参数的模板重载，使用辅助工具 `_min_variadic<T>/_max_variadic<T>`。这些辅助函数将参数包展开为数组（末尾添加哨兵元素避免零大小数组），然后遍历求极值。

```cpp
template<typename T, typename... Args>
inline T _max_variadic(T r, T v, Args... rest) {
    T arr[] = {static_cast<T>(rest)..., T{}};
    T result = r > v ? r : v;
    for (std::size_t i = 0; i < sizeof...(rest); i++)
        if (arr[i] > result) result = arr[i];
    return result;
}
```

覆盖的函数：`max_int/min_int`, `max_real/min_real`, `max_double/min_double`, `max0/min0`, `amax0/amin0`, `amax1/amin1`, `max1/min1`, `dmax1/dmin1`。

### 3. `generator.py` — 无需修改

生成器中原本有两处针对 `"std::min"` 和 `"std::max"` 的特殊处理（使用 `{...}` initializer_list 语法）。由于 `ast_nodes.py` 的映射已改为 `f2c::` 前缀，这些条件不再匹配，生成器自然回退到普通函数调用语法 `f2c::dmin1(a, b, c)`。可变参数模板重载会自动匹配 3+ 参数。

## 影响范围

- **新增文件**: 无
- **修改文件**: `deepf2c/ast_nodes.py`, `deepf2c/runtime/intrinsics.h`
- **PASS 案例**: `dmaxANDdmint`

## 状态

- [x] dmaxANDdmint: PASS
