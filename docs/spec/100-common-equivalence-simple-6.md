# fix: common_equivalence_simple_6 — Multi-type EQUIVALENCE with COMMON, substring-offset alias

## 问题描述

Test `common_equivalence_simple_6.f` verifies EQUIVALENCE with character arrays of different lengths overlaid on the same COMMON block memory. The test includes:

- `CHARACTER*3 s3(2)` (6 bytes) and `CHARACTER*8 s8` in COMMON `/com/`
- `CHARACTER*6 s6` equivalenced to `s3`
- `CHARACTER*2 s2(3)` equivalenced to `s3`
- `CHARACTER*4 s4(2)` equivalenced to `s8`
- `CHARACTER*8 s8e` equivalenced to `s8`
- `CHARACTER*1 s1(5)` equivalenced to `s3(2)` (offset within another array)

All aliases map to the same COMMON storage `com_[48]` at correct byte offsets, and writes through one variable are visible through others.

Fortran output:
```
AbCdEf
Pq
rS
tu
gHI
jkL
Abcd
efgH
j
k
L
A
b
```

## 修改方案

No code changes needed. The existing EQUIVALENCE handling in the pipeline correctly computes byte offsets within the COMMON block and generates pointer aliases that reference the correct positions in `com_[N]` storage. The generated C++ maps each equivalence alias to the correct offset via `reinterpret_cast` on `com_ + offset`.

The Fortran code compiles with ifort (`--fc ifort`) and the generated C++ produces identical output in diff mode.

## 变更文件

No source files modified — existing infrastructure handles this case.

## 测试结果

```
$ python3 run.py --int8 --real8 --clean common_equivalence_simple_6
Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] common_equivalence_simple_6 ... ✓
Phase 2: CMake configure ...
  ✓ Configure done
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_common_equivalence_simple_6_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS common_equivalence_simple_6
```
