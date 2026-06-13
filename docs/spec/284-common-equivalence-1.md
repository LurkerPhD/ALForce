# fix: common_equivalence_1 — EQUIVALENCE between COMMON block array and local DIMENSION array

## 问题描述

测试 `test/common_equivalence_1.f` 将 `nums`（位于 COMMON 块 `/scr/` 中的数组）与 `numse`（通过 `DIMENSION` 声明的局部数组）进行 `EQUIVALENCE` 关联。测试代码：

```fortran
      program prog
      common /scr/ nums(4), numx
      dimension numse(4)
      equivalence(nums, numse)
      do i=1,4
        numse(i) = 10 + i
      enddo
      write(6, *) nums(2), nums(1), nums(4), numx
      write(6, *) numse
      end
```

该案例原本处于 DIFF 状态，实际检查发现已 PASS。

## 修改方案

无需代码修改。该案例的 EQUIVALENCE 模式——COMMON 块数组与局部 DIMENSION 数组之间的别名——已由之前的 EQUIVALENCE 相关修改正确处理。生成代码中 `numse` 被直接实现为 `nums` 的引用别名：

```cpp
f2c::common_arr<f2c_integer, 4>& nums = *reinterpret_cast<f2c::common_arr<f2c_integer, 4>*>(scr_ + 0);
f2c::common_arr<f2c_integer, 4>& numse = nums;
```

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | common_equivalence_1 从 `⚠ 输出不一致` 移至 `✅ 已完成`；更新统计表 |
| `docs/spec/284-common-equivalence-1.md` | 新增：记录本次 PASS |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean common_equivalence_1
...
Phase 5: Compare — 1/1 PASS common_equivalence_1
```
