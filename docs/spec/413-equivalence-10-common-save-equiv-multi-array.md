# fix: equivalence_10 — COMMON + SAVE + EQUIVALENCE 多数组混合用例

## 问题描述

**Fortran 源码** (`test/equivalence_10.f`):

```fortran
program prog
common /scr/ nc(2)
dimension nce(2)
dimension ns(2), nse(2)
save ns
dimension nl(2), nle(2)
equivalence (nc, nce), (ns, nse), (nl, nle)
nc(1) = 56
nc(2) = -56
ns(1) = 34
ns(2) = -34
nl(1) = 12
nl(2) = -12
write(6, *) nc, ns, nl
write(6, *) nse, nle, nce
end
```

该测试组合了三种 EQUIVALENCE 场景：
- `nc(2)` 属于 COMMON 块 `/scr/`，与 `nce(2)` 等价
- `ns(2)` 声明了 `SAVE`，与 `nse(2)` 等价
- `nl(2)` 是纯局部变量，与 `nle(2)` 等价

且所有变量均为数组，需要正确处理数组维度和 EQUIVALENCE 别名。

预期输出：
```
56 -56 34 -34 12 -12
34 -34 12 -12 56 -56
```

## 测试结果

```
$ python3 run.py equivalence_10 --int8 --real8 --clean

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] equivalence_10 ... ✓
  1 converted  (total: 1)

Phase 2: CMake configure ...
  ✓ Configure done

Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_equivalence_10_cpp ... ✓
  1 built  (total: 1)

Phase 4: Run & compare (1 tests)
    [1/1] PASS equivalence_10
```

## 变更文件

本次无代码变更，该用例此前因 Pipeline 转换阶段标记为失败，经调试发现已随此前对 EQUIVALENCE + COMMON + SAVE 的修复自动通过。

## 测试结果

gfortran 和 ifort 均已 PASS，存量用例回归测试未受影响。
