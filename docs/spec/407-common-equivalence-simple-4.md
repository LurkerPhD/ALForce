# fix: common_equivalence_simple_4 — EQUIVALENCE 跨主程序和子程序访问 COMMON 块

## 问题描述

**Fortran 源码** (`test/common_equivalence_simple_4.f`):

```fortran
      program prog
      common /first/ n1, n2(2)
      dimension nums(3)
      equivalence(nums, n1)
      equivalence(m2, n2)
      n1 = 25
      n2(1) = 93
      n2(2) = 37
      write(6, *) nums
      call sub
      write(6, *) nums
      write(6, *) m2
      end

      subroutine sub
      common /second/ n2
      n2 = 54
      write(6, *) n2
      end
```

该案例涉及以下场景的组合：
1. **COMMON 块 + EQUIVALENCE** — `n1` 和 `n2(2)` 在 COMMON `/first/` 中，通过 `EQUIVALENCE` 将局部数组 `nums` 与 `n1` 对齐，将未声明的变量 `m2` 与 `n2` 对齐
2. **EQUIVALENCE 绑定 COMMON 段首地址** — `EQUIVALENCE(nums, n1)` 使 `nums` 直接映射到 COMMON 块 `/first/` 的起始地址（即 `n1` 的位置），因此 `nums(1)` 等价于 `n1`，`nums(2)` 等价于 `n2(1)`，`nums(3)` 等价于 `n2(2)`
3. **子程序中的独立 COMMON 块** — `sub` 子程序有自己的 COMMON `/second/`，其中的 `n2` 是标量，与主程序的 `n2(2)` 数组完全无关
4. **跨过程访问** — 主程序调用 `sub` 后，`nums` 内容不受影响，验证了不同 COMMON 块的隔离性

输出：
```
25                    93                    37
                    54
                    25                    93                    37
                    93
```

- 第 1 行：`nums = (25, 93, 37)` — `n1=25, n2(1)=93, n2(2)=37`，`nums` 通过 EQUIVALENCE 与 COMMON 块共享内存
- 第 2 行：`sub` 中独立的 `/second/` 块的 `n2 = 54`
- 第 3 行：`sub` 返回后 `nums` 不变，证明 `/second/` 与 `/first/` 完全独立
- 第 4 行：`m2` 等效于 `n2(1) = 93`

## 修改方案

无需修改。该案例在现有 pipeline 中直接 PASS，说明 `codegen/generator.py` 已正确支持：
- COMMON 块中变量与局部变量的 EQUIVALENCE（将局部数组指针指向 COMMON 块偏移）
- EQUIVALENCE 中无下标变量（`m2` 与 `n2` 对齐，取 `n2(1)` 位置）
- 多 COMMON 块隔离（`/first/` 和 `/second/` 各自独立分配存储）

生成的 C++ 中，`nums` 通过 `reinterpret_cast<f2c_integer*>(first_ + 0)` 直接映射到 `/first/` 块起始地址；`m2` 通过 `n2[(1 - 1) - 0]` 引用数组首元素。

## 变更文件

无需变更。

## 测试结果

```
$ python3 run.py --int8 --real8 --clean common_equivalence_simple_4

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] common_equivalence_simple_4 ... ✓
  1 converted  (total: 1)

Phase 2: CMake configure ...
  ✓ Configure done

Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_common_equivalence_simple_4_cpp ... ✓
  1 built  (total: 1)

Phase 4: Run & compare (1 tests)
    [1/1] PASS common_equivalence_simple_4
```

存量用例回归测试未受影响。
