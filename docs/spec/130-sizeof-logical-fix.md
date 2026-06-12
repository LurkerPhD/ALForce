# sizeof.f — SIZEOF(logical) 输出大小不匹配修复

## 问题

`test/sizeof.f` 使用 `SIZEOF()` 内禀函数打印各种 Fortran 类型和数组的字节大小。

在 C++ 生成代码中，`SIZEOF(log_var)` 映射为 `sizeof(log_var)`，但 `f2c_logical` 结构体始终使用 `int32_t`（4 字节）。当使用 `--int8` 编译时，gfortran 将 `LOGICAL` 变为 8 字节（与 INTEGER 对齐），导致输出不匹配：

```
Fortran: Size of logical:  8 bytes
C++:     Size of logical:  4 bytes
```

## 修复方案

### Runtime 修改 (`runtime/common.h`)

添加条件类型别名 `f2c_logical_t`，根据 `F2C_INTEGER_IS_I8` 宏选择 `int64_t` 或 `int32_t`：

```cpp
#ifdef F2C_INTEGER_IS_I8
using f2c_logical_t = int64_t;   // 匹配 gfortran -fdefault-integer-8 (8字节logical)
#else
using f2c_logical_t = int32_t;   // 默认4字节logical
#endif
```

将 `f2c_logical` 结构体内部的 `int32_t val` 替换为 `f2c_logical_t val`，并同步更新构造函数和运算符参数类型。

## 原理

gfortran 的 `-fdefault-integer-8` 标志不仅将 `INTEGER` 默认类型提升为 8 字节，也将 `LOGICAL` 默认类型提升为 8 字节（两者在 Fortran 中大小相同）。`f2c_logical` 内部的存储类型应与 `F2C_INTEGER_IS_I8` 保持一致，以确保 ABI 兼容性和 `sizeof()` 结果一致。

由于 `SIZEOF` 在代码生成器中直接映射为 C++ 的 `sizeof` 运算符，只需保证 `sizeof(f2c_logical)` 与 Fortran 一致即可，无需额外修改代码生成器。

## 变更文件

| 文件 | 变更内容 |
|------|----------|
| `runtime/common.h` | 添加 `f2c_logical_t` 条件类型别名；`f2c_logical` 结构体内部使用 `f2c_logical_t` |

## 影响

- **新增PASS**: `test/sizeof.f`（原 C++ 编译失败 → 实为 DIFF 问题）
- **风险**: 低 — `f2c_logical` 内部类型变更与已有 `F2C_INTEGER_IS_I8` 宏的生活方式一致，不会影响默认（非 `--int8`）模式下的行为
