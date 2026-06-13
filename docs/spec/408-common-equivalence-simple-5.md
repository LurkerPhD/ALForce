# fix: common_equivalence_simple_5 — EQUIVALENCE 数组覆盖整个 COMMON 块

## 问题描述

**Fortran 源码** (`test/common_equivalence_simple_5.f`):

```fortran
      program prog
      common /all/ n1(2), n2(2,3)
      dimension m1(8)
      equivalence (m1, n1)
      dimension m1a(2)
      equivalence (m1a, n1(1))
      dimension m1b(2)
      equivalence (m1b(1), n1)
      dimension m1c(2)
      equivalence (m1c(1), n1(1))
      dimension m2(6)
      equivalence (m2, n2)
      dimension m2a(6)
      equivalence (m2a, n2(1,1))
      dimension m2b(6)
      equivalence (m2b(1), n2)
      dimension m2c(6)
      equivalence (m2c(1), n2(1,1))
      do i=1,8
        m1(i) = i+19
      enddo
      write(6, *) n1
      write(6, *) n2
      write(6, *) m1
      write(6, *) m1a
      write(6, *) m1b
      write(6, *) m1c
      write(6, *) m2
      write(6, *) m2a
      write(6, *) m2b
      write(6, *) m2c
      end
```

该案例测试 **EQUIVALENCE 数组覆盖整个 COMMON 块**的场景：

1. **COMMON `/all/`** 包含 `n1(2)` 和 `n2(2,3)`，共 8 个整型元素
2. **`m1(8)`** 通过 `EQUIVALENCE(m1, n1)` 将 `m1` 映射到 COMMON 块起始地址，覆盖全部 8 个元素（因为 `n1` 起始于偏移 0，但只有 2 个元素，后续 6 个元素来自 `n2`）
3. **各类下标变体** — 有/无下标的 EQUIVALENCE 表达式：`m1a(2)` vs `n1(1)`，`m1b(1)` vs `n1`，`m2b(1)` vs `n2` 等
4. **写全覆盖** — 通过 8 个 WRITE 语句验证所有等价变量都能正确读取到 COMMON 块中的数据

关键语义：Fortran 中 `EQUIVALENCE(m1, n1)` 等价于将 `m1` 的起始地址与 `n1`（即 COMMON 块 `/all/` 的偏移 0）对齐。由于 `m1` 声明为 `dimension m1(8)` 而 COMMON 块总大小为 8 个整型，`m1` 实际上覆盖了整个 COMMON 块。赋值 `m1(i) = i+19` 会填入 `n1` 和 `n2` 的所有元素。

预期输出：
```
20                    21
22                    23                    24                    25
20                    21                    22                    23                    24                    25                    26                    27
20                    21
20                    21
20                    21
20                    21                    22                    23                    24                    25
20                    21                    22                    23                    24                    25
20                    21                    22                    23                    24                    25
20                    21                    22                    23                    24                    25
```

## 修改方案

无需修改。该案例在现有 pipeline 中直接 PASS，说明 `codegen/generator.py` 已正确支持：
- COMMON 块中数组的 EQUIVALENCE 映射（局部数组指针指向 COMMON 块偏移位置）
- EQUIVALENCE 中无下标变量与数组变量的混合配对（`m1b(1)` vs `n1`）
- EQUIVALENCE 中带起始下标的表达式（`n1(1)`，`n2(1,1)`，`m1c(1)`）
- 多维度数组 `n2(2,3)` 通过 EQUIVALENCE 被 1 维数组 `m2(6)` 覆盖

生成的 C++ 中，`m1` 通过 `reinterpret_cast<f2c_integer*>(all_ + 0)` 映射到 `/all/` 块起始地址；`m2` 通过 `reinterpret_cast<f2c_integer*>(all_ + 2)` 映射到 `n2` 区域。下标计算 `F2C_IDX2(i, j, d1)` 宏确保列优先内存布局。

## 变更文件

无需变更。

## 测试结果

```
$ python3 run.py --int8 --real8 --clean common_equivalence_simple_5

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] common_equivalence_simple_5 ... ✓
  1 converted  (total: 1)

Phase 2: CMake configure ...
  ✓ Configure done

Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_common_equivalence_simple_5_cpp ... ✓
  1 built  (total: 1)

Phase 4: Run & compare (1 tests)
    [1/1] PASS common_equivalence_simple_5
```

存量用例回归测试未受影响。
