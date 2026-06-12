# array_origin: Non-standard array lower bounds

## 问题描述

测试用例 `test/array_origin.f` 声明了带有非标准起始下标的数组：

```fortran
dimension nums1(0:1)
dimension nums2(0:1, -1:2)
dimension nums3(0:1, 3, -1:2)
```

- `nums1` 下界 0、上界 1
- `nums2` 第一维 0:1，第二维 -1:2
- `nums3` 第一维 0:1，第二维默认 1:3，第三维 -1:2

此前标记为 **输出不一致 (DIFF)**，需要验证 codegen 对非标准下界数组的索引偏移计算是否正确。

## 分析

### 索引偏移公式

生成器通过 `_lower_bounds` 和 `_upper_bounds` 跟踪每个维度的范围，访问元素时自动减去下界：

| Fortran 访问 | C++ 生成 |
|---|---|
| `nums1(i)` | `nums1[(i - 0)]` |
| `nums2(i,k)` | `nums2[((i - 0)) + ((k - -1)) * (2)]` |
| `nums3(i,j,k)` | `nums3[((i - 0)) + ((j - 1)) * (2) + ((k - -1)) * (2 * 3)]` |

其中：
- 乘数 `(2)` 和 `(2 * 3)` 由各维度的尺寸推导（上界 − 下界 + 1）
- 列主序存储（Fortran 标准）

### 写入输出

I/O 输出使用 `f2c::ido` 隐式迭代器，同样正确应用下界偏移：

```cpp
f2c::write(6, "(2i3)"), f2c::ido(0, 1, [&](f2c_integer i) { return nums1[(i - 0)]; });
f2c::write(6, "(8i4)"), f2c::ido((-1), 2, [&](f2c_integer k) { return f2c::ido(0, 1, [&, k](f2c_integer i) { return nums2[(i - 0) + (k - -1) * (2)]; }); });
f2c::write(6, "(8i5)"), f2c::ido((-1), 2, [&](f2c_integer k) { return f2c::ido(1, 3, [&, k](f2c_integer j) { return f2c::ido(0, 1, [&, k, j](f2c_integer i) { return nums3[(i - 0) + (j - 1) * (2) + (k - -1) * (2 * 3)]; }); }); });
```

### 数组分配

分配尺寸正确使用各维度元素个数：

```cpp
f2c_integer nums1[2] = {0};
f2c_integer nums2[(2) * (4)] = {0};
f2c_integer nums3[(2) * (3) * (4)] = {0};
```

`nums1`: 1 维 × 2 元素  
`nums2`: 2 × 4 = 8 元素  
`nums3`: 2 × 3 × 4 = 24 元素

## 验证

```text
Fortran:
  10 11
  -1  99   0 100   1 101   2 102
   29  229   59  259   89  289   30  230
   60  260   90  290   31  231   61  261
   91  291   32  232   62  262   92  292

C++:
  10 11
  -1  99   0 100   1 101   2 102
   29  229   59  259   89  289   30  230
   60  260   90  290   31  231   61  261
   91  291   32  232   62  262   92  292
```

**完全一致。**

## 影响范围

- 仅标记 `array_origin` 为 PASS
- 不影响其他已有 PASS 测试

## 状态

- ✅ `array_origin` — PASS（转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
