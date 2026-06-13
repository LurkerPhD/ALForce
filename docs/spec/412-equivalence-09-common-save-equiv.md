# fix: equivalence_09 — COMMON + SAVE + EQUIVALENCE 混合用例

## 问题描述

**Fortran 源码** (`test/equivalence_09.f`):

```fortran
program prog
common /scr/ nc
save ns
equivalence (nc, nce), (ns, nse), (nl, nle)
nc = 56
ns = 34
nl = 12
write(6, *) nc, ns, nl
write(6, *) nse, nle, nce
end
```

该测试同时组合了三种场景：
- `nc` 属于 COMMON 块 `/scr/`，与 `nce` 等价
- `ns` 声明了 `SAVE`，与 `nse` 等价
- `nl` 通过 EQUIVALENCE 隐式声明，与 `nle` 等价

预期输出：
```
56 34 12
34 12 56
```

## 测试结果

gfortran 和 ifort 均已 PASS:

```
$ python3 run.py equivalence_09 --int8 --real8 --clean --fc ifort

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] equivalence_09 ... ✓
  1 converted  (total: 1)

Phase 2: CMake configure ...
  ✓ Configure done

Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_equivalence_09_cpp ... ✓
  1 built  (total: 1)

Phase 4: Run & compare (1 tests)
    [1/1] PASS equivalence_09
```

```
$ python3 run.py equivalence_09 --int8 --real8 --clean --fc gfortran
...
    [1/1] PASS equivalence_09
```

存量用例回归测试未受影响。
