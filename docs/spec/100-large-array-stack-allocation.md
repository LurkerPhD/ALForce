# 大数组栈溢出修复 — triple\_3d.f

## 问题描述

`test/triple_3d.f` 测试案例在 C++ 编译成功后运行时报 Segmentation Fault。

## 原因分析

该测试声明了三个三维数组：
```fortran
parameter(n1=110, n2=120, n3=130)
dimension field1(n1, n2, n3)
dimension field2(n1, n2, n3)
dimension field3(n1, n2, n3)
```

每个数组含有 `110 × 120 × 130 = 1,716,000` 个元素。启用 `--real8` 后 `f2c_real` 为 `double`（8 字节），单个数组占用约 **13.7 MB**，三个数组合计约 **41 MB**。

生成器原有逻辑将此类数组声明为 C 风格栈数组：
```cpp
f2c_real field1[n1 * n2 * n3] = {0};
```

Linux 默认栈大小为 8 MB，41 MB 的栈分配导致 **栈溢出 → 段错误**。gfortran 对大数组使用堆分配，因此 Fortran 版本正常工作。

## 修复方案

在 `deepf2c/codegen/generator.py` 中：

1. **栈数组 → `std::vector`**：对元素数 ≥ 262,144（约 2 MB 对 8 字节元素）的局部数组，使用 `std::vector<T>` 替代 C 风格栈数组。对于维度含变量的数组（无法计算确切大小），若维数 ≥ 3 也使用 `std::vector`（启发式策略）。

2. **指针传递适配**：`std::vector` 的 `&vec` 不可直接转为 `T*`，因此通过 `vec.data()` 获取底层指针。修改 `_emit_call()` 中对 `self._vector_vars` 集合中的变量使用 `.data()` 替代 `&var`。

### 变更文件

| 文件 | 修改 |
|------|------|
| `deepf2c/codegen/generator.py` | 添加 `_vector_vars` 集合；声明逻辑中检测大数组并改用 `std::vector`；调用参数中 vector 变量使用 `.data()` |

## 影响范围

- 所有使用大局部数组的测试案例均受益
- 小数组仍使用栈分配，无性能影响
- 参数数组（dummy arguments）不受影响
- `static`/SAVE 数组不受影响（已有 `static` 关键字）
