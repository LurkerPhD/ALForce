# complex32 I/O support and f2c_c32 assignment fix

## 问题描述

测试用例 `test/complex.f` 使用了 `complex*8`、`complex*16`、`complex*32` 三种复数类型，使用 `cmplx()` 和 `dcmplx()` 内建函数赋值后通过 `WRITE(6, *)` 打印。C++ 编译和输出对比均失败，表现为：

1. **C++ 编译错误**: `f2c_c32` 类型变量 `cnum_32` 被赋值为表达式的 `.r` 成员（实部），类型为 `f2c_r8`（double），无法赋值给 `f2c_c32`
2. **输出解码错误**: `f2c_c32` 类型在 I/O 系统中无专门处理分支，落入通用 `else` 分支，按原始二进制写出（`fwrite(val.data(), ...)`），导致 `utf-8` 解码失败

## 问题定位

### 1. 代码生成器 `f2c_c32` 被误判为实数类型（`codegen/generator.py`）

在 `_emit_assignment()` 方法中，约第 5862-5883 行有一段逻辑：
> 复数表达式赋值给实数变量 → 提取实部（`.r`）

判断条件为：

```python
is_real_target = vt and vt not in ("f2c_complex", "f2c_dcomplex", "f2c::f2c_complex", "f2c::f2c_dcomplex")
```

`f2c_c32` 不在排除列表中，因此 `cnum_32 = cmplx(1, 2)` 被错误地生成为 `(cnum_32 = (f2c::cmplx_float(1, 2)).r)`。

### 2. I/O 系统未处理 `f2c_c32`（`runtime/write.h`）

`write_default_fp()`、`write_default_nospace_fp()`、`write_one_fmt()`、`write_one_default()` 四个函数均有 `f2c_complex` 和 `f2c_dcomplex` 的分支，但缺少 `f2c_c32` 分支。`f2c_c32` 默认匹配到通用分支（调用 `.data()` / `.size()` 进行二进制输出），导致 `f2c_c32` 输出时产生不可读的二进制数据。

## 修改内容

### `deepf2c/codegen/generator.py`

将 `is_real_target` 判断中的硬编码排除列表替换为变量 `_complex_types`，并加入 `"f2c_c32"` 和 `"f2c::f2c_c32"`：

```python
_complex_types = ("f2c_complex", "f2c_dcomplex", "f2c_c32",
                  "f2c::f2c_complex", "f2c::f2c_dcomplex", "f2c::f2c_c32")
is_real_target = vt and vt not in _complex_types
```

同时 `_has_complex_ref()` 内联函数也使用同一 `_complex_types` 常量，确保类型识别一致。

### `deepf2c/runtime/write.h`

1. **新增 `fortran_list_real_ld()` 函数**: 针对 `long double`（`f2c_r16`）的列表导向格式化输出函数，使用 33 位有效数字（匹配 ifort complex*32 的输出精度），使用 `%Lf`/`%Le` 格式和 `fabsl()`/`powl()`/`log10l()` 等 long double 数学函数。

2. **`write_default_fp()` 中添加 `f2c_c32` 分支**: 调用 `fortran_list_real_ld()` 格式化实部和虚部，输出 ` (re,im)` 格式（带前导空格）。

3. **`write_default_nospace_fp()` 中添加 `f2c_c32` 分支**: 同上，但无前导空格。

4. **`write_one_fmt()` 中添加 `f2c_c32` 分支**: 委托给实部和虚部的格式输出。

5. **`write_one_default()` 中添加 `f2c_c32` 宽度估计**: 估计宽度为 90 字符（2 × 44 字段宽度）。

## 生成代码效果

```
// 修改前（build 失败）
f2c_c32 cnum_32 = {0};
cnum_32 = (f2c::cmplx_float(1, 2)).r;  // 编译错误: f2c_r8 → f2c_c32

// 修改后
f2c_c32 cnum_32 = {0};
cnum_32 = f2c::cmplx_float(1, 2);       // 正确调用 operator=(const f2c_complex&)
```

## 影响范围

- 直接影响使用 `complex*32` 类型的测试例的输出正确性
- 不影响 f2c_complex / f2c_dcomplex 的输出格式
- 不影响不含 complex*32 的测试例
- `data_types` 的 DIFF 是预存在的 LOGICAL T/F 差异，与本次修改无关
- `complex_bug` 的 build 失败是预存在的 common_arr 类型不匹配问题，与本次修改无关

## 状态

- ✅ `complex` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
- ✅ `complex1` — PASS（同因修复，之前为 build 失败）
- ✅ `complex3` — PASS（同因修复，之前为 build 失败）
- ✅ `complex_func` — PASS（同因修复，之前为 convert 失败）
- ✅ `complex_arg_demo` — PASS（同因修复，之前为 DIFF 差异）
