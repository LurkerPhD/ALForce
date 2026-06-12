# complex_bug PASS - EQUIVALENCE 跨类型别名编译修复

## 问题描述

`test/complex_bug.f` 中，多个不同类型的数组（`REAL`, `DOUBLE PRECISION`, `COMPLEX`）通过 `EQUIVALENCE` 共享同一段 COMMON 存储（`/ZZZZZZ/ A(1)`）。生成的 C++ 代码尝试将类型不同的 `common_arr` 引用绑定到一起，导致 C++ 编译错误：

```
error: invalid initialization of reference of type 'f2c::common_arr<f2c_dcomplex, 1>&'
       from expression of type 'f2c::common_arr<double, 1>'
```

## 根因分析

`codegen/generator.py` 中 `_emit_equivalence_refs` 在生成 COMMON 数组的完整数组别名时，仅通过元素个数是否相等判断能否使用引用（line 2264），未检查别名类型与基变量类型是否兼容。

当 `COMPLEX AC(1)` 别名 `REAL A(1)` 时（二者元素个数均为 1），代码生成 `f2c::common_arr<f2c_dcomplex, 1>& ac = a;`，但 `a` 的实际类型是 `common_arr<f2c_real, 1>`，类型不匹配导致编译失败。

同理适用于 `DOUBLE PRECISION` 别名的情形。

## 修改内容

| 文件 | 修改 |
|------|------|
| `deepf2c/codegen/generator.py` | `_emit_equivalence_refs` 中，在元素个数相等的基础上，增加类型兼容性检查。通过 `_common_var_types_info` 查出基变量的 Fortran 类型，调用 `_c_type()` 映射为 C++ 类型后与别名类型比较。类型不匹配时，走 `reinterpret_cast` 路径从 COMMON 缓冲区生成裸指针。 |

## 生成的 C++ 代码示例

修改后，类型兼容的别名（`b`, `c`, `d` 均为 `REAL`）仍使用引用：
```cpp
f2c::common_arr<f2c_real, 1>& b = a;
```

类型不匹配的别名（`COMPLEX`, `DOUBLE PRECISION`）使用裸指针：
```cpp
f2c_dcomplex* ac = reinterpret_cast<f2c_dcomplex*>(zzzzzz_ + 0);
f2c_double* ad = reinterpret_cast<f2c_double*>(zzzzzz_ + 0);
```

## 影响范围

### 回归检查

修改后其他已 PASS 案例均不受影响：
- 类型匹配的 EQUIVALENCE 别名仍使用引用路径
- 仅当基变量与别名类型不兼容时才切换为裸指针

### 潜在受影响案例

涉及跨类型 EQUIVALENCE 的案例此前处于 C++ 编译失败状态，修复后可能转为 DIFF 或 PASS：
- `equivalence_01`, `equivalence_04`, `equivalence_05`, `equivalence_07`, `equivalence_09`
- `equivalence_mixed`
- `common_equivalence_*` 系列中尚未 PASS 的案例

## 状态

- [x] `complex_bug` — PASS (ifort + g++)
