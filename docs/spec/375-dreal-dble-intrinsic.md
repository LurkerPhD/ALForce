# fix: DREAL/DBLE intrinsic — `dreal`

## 问题描述

`test/dreal.f` 使用 `DREAL(z)` 和 `DBLE(z)` 提取双精度复数 `COMPLEX*16` 的实部：

```fortran
program test_complex
    complex*16 :: z
    real*8 :: re_z1
    real*8 :: re_z2
    z = (3.14159d0, 2.71828d0)
    re_z1 = DBLE(z)
    re_z2 = dreal(z)
    print *, re_z1
    print *, re_z2
end program test_complex
```

### 问题 1: DREAL 未注册到内在函数表

`DREAL` 是 GNU/Intel Fortran 扩展，提取双精度复数的实部。它未注册到 `FORTRAN_INTRINSIC_TO_C`，导致代码生成器将其视为外部函数调用（`F2C_ABI_PROC(dreal)`），同时因赋值左侧是 real 类型而自动添加 `.r` 后缀：

```cpp
// 生成错误代码
re_z2 = (F2C_ABI_PROC(dreal)(&_f2c_tmp_0)).r;
```

### 问题 2: DBLE 映射为 static_cast 无法处理复数参数

`DBLE` 映射为 `"static_cast<double>"`，对实数/整数没问题，但对复数类型 `f2c_dcomplex` 无法编译——C++ 不允许 `static_cast<double>` 作用于 struct 类型。同时 `.r` 后缀检测逻辑未排除 `DBLE`，导致：

```cpp
// 生成错误代码
re_z1 = (static_cast<double>(z)).r;
```

## 修改方案

### 1. runtime 增加重载的 `f2c::dble()` 分发函数

在 `deepf2c/runtime/intrinsics.h` 中增加覆盖全部 Fortran 参数类型的重载：

```cpp
inline f2c_double dble(f2c_real a)           { return static_cast<f2c_double>(a); }
inline f2c_double dble(f2c_integer a)        { return static_cast<f2c_double>(a); }
inline f2c_double dble(const f2c_complex& z)  { return z.r; }
inline f2c_double dble(const f2c_dcomplex& z) { return z.r; }
```

保留原有的 `dble_real`/`dble_int`/`dble_complex` 不分发函数以兼容其他已通过用例。

### 2. runtime 增加 `dreal` 的单精度复数重载

```cpp
inline f2c_double dreal(const f2c_complex& z)  { return z.r; }
```

### 3. 更新内在函数映射表

```python
# deepf2c/ast_nodes.py
"DBLE":   "f2c::dble",      # 原为 "static_cast<double>"
"DREAL":  "f2c::dreal",     # 新增
```

### 4. 修复代码生成器中 `.r` 后缀的排除逻辑

在 `deepf2c/codegen/generator.py` 的 `.r` 提取保护条件中添加 `f2c::dble(` 和 `f2c::dreal(` 排除项，避免这些已返回 real 类型的内在函数被错误地附加 `.r` 后缀。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/intrinsics.h` | 增加 `f2c::dble()` 重载分发函数；增加 `dreal` 的单精度复数重载 |
| `deepf2c/ast_nodes.py` | `DBLE` 映射改为 `f2c::dble`；新增 `DREAL` → `f2c::dreal` 映射 |
| `deepf2c/codegen/generator.py` | `.r` 提取逻辑增加 `f2c::dble(` 和 `f2c::dreal(` 排除条件 |

## 测试结果

```
$ python3 run.py dreal --fc ifort --cc g++ --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS dreal
...

$ python3 run.py dfloat dimag dcmplx --fc ifort --cc g++ --int8 --real8 --clean
...
Phase 4: Run & compare (3 tests)
    [1/1] PASS dfloat
    [2/2] PASS dimag
    [3/3] PASS dcmplx
...
```
