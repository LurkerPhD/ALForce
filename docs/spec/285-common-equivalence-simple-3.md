# fix: common_equivalence_simple_3 — EQUIVALENCE between COMMON block scalar and local DIMENSION array with non-1 lower bounds

## 问题描述

测试 `test/common_equivalence_simple_3.f` 将 COMMON 块 `/tab/` 中的标量 `na` 与局部 `DIMENSION` 数组 `nums(17)` 进行 `EQUIVALENCE` 关联。COMMON 块包含多个具有非默认下标的数组（`nc(0:1)`、`nd(-1:2, 3)`）：

```fortran
      program prog
      common /tab/ na, nb(2), nc(0:1), nd(-1:2, 3)
      dimension nums(17)
      equivalence (na, nums)
      do i=1,17
        nums(i) = 83 + i
      enddo
      write(6, *) na, nb, nc, nd
      end
```

该案例原本处于 DIFF 状态，实际检查发现已 PASS。

## 修改方案

无需代码修改。该案例的 EQUIVALENCE 模式——COMMON 块标量与局部 DIMENSION 数组之间的别名——已由之前的 EQUIVALENCE 和 COMMON 数组偏移处理正确实现。生成代码中 `nums` 被直接实现为指向 COMMON 存储的指针：

```cpp
// COMMON /tab/ (136 bytes)
f2c_integer& na = *reinterpret_cast<f2c_integer*>(tab_ + 0);
f2c::common_arr<f2c_integer, 2>& nb = *reinterpret_cast<f2c::common_arr<f2c_integer, 2>*>(tab_ + 8);
f2c::common_arr<f2c_integer, 2>& nc = *reinterpret_cast<f2c::common_arr<f2c_integer, 2>*>(tab_ + 24);
f2c::common_arr<f2c_integer, 12>& nd = *reinterpret_cast<f2c::common_arr<f2c_integer, 12>*>(tab_ + 40);

// EQUIVALENCE aliases
f2c_integer* nums = reinterpret_cast<f2c_integer*>(tab_ + 0);
```

COMMON 块含有非默认下标的数组（`nc(0:1)` 和 `nd(-1:2, 3)`）时，代码生成器正确计算了存储偏移量（`tab_ + 0`, `tab_ + 8`, `tab_ + 24`, `tab_ + 40`），等价别名 `nums` 也正确指向 COMMON 基地址。

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | common_equivalence_simple_3 从 `⚠ 输出不一致` 移至 `✅ 已完成`；更新统计表 |
| `docs/spec/285-common-equivalence-simple-3.md` | 新增：记录本次 PASS |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean common_equivalence_simple_3
...
Phase 5: Compare — 1/1 PASS common_equivalence_simple_3
```
