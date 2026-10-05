# gap_external_module_explicit_shape_arg

跨文件测试：被转换的 `USE_STRN.f90` 把 **USE 导入的、来自跨文件外部模块的
显式形状（explicit-shape，非 ALLOCATABLE）数组** `STRAIN(9)` 作为**整数组
实际参数**传给显式形状 callee 时，alforce 生成的 C++ 编译失败（BUILD_FAIL）。

## 触发机制（根因链）

1. 定义模块 `MOD.f90` 声明 `REAL(8) :: STRAIN(9)`（显式形状，非 ALLOCATABLE）。
2. **MOD.f90 与被转换单元 `USE_STRN.f90` 在同一次 pipeline 转换中**（对应全量
   转换中 MODEL_STUF.f03 与 SOLID_STRAIN_OUTPUTS.f90 同时转换）→ `STRAIN`
   进入 `global_symbols` 且 `is_array=True` → 整数组实参被
   `CallABIClassifierPass` 分类为 `"array"` → lowering 生成 `CppDataRef` →
   `F2C_ABI_MODULE(gap_ext_expl_mod, strain).data()`。
3. 但 `module_use_pass` 的跨文件路径（converted 但不同 TU）为使用单元的头文件
   生成 **裸 C 数组** extern：`extern f2c_r8 F2C_ABI_MODULE(gap_ext_expl_mod,
   strain)[9];`。
4. 裸 C 数组 `f2c_r8 [9]` **没有 `.data()` 成员** → g++ BUILD_FAIL：
   `request for member 'data' in '__gap_ext_expl_mod_MOD_strain', which is of
   non-class type 'f2c_r8 [9]'`。

> 注：若 MOD.f90 **不在**转换列表（纯外部模块），`STRAIN` 不进 `global_symbols`，
> 实参被分类为 `"scalar"` → 生成 `&strain`（可编译）。因此复现必须让模块与
> 使用单元**同批转换**——与全量 pipeline 中 MODEL_STUF.f03 + SOLID_STRAIN_OUTPUTS.f90
> 的实际情况一致。

## 与既有案例的区别

- `gap_module_array_explicit_shape`（已修复）：**ALLOCATABLE / deferred-shape**
  数组 → `f2c::fortran_array` descriptor → 传 descriptor 地址（`&arr`）→
  运行时 CRASHED。
- 本案例：**显式形状**数组 → 裸 C 数组 extern → 生成 `.data()` 调用 →
  编译期 BUILD_FAIL。两条路径互不相交，descriptor 修复不覆盖此场景。

## 文件关系

- `MOD.f90` — 定义 `GAP_EXT_EXPL_MOD`，含 `REAL(8) :: STRAIN(9)`（显式形状）。
  在转换列表中（与真实全量转换中 MODEL_STUF.f03 被转换一致），但 C++ 可执行
  文件仍以 native Fortran 编译它（提供符号 `__gap_ext_expl_mod_MOD_strain`）。
- `USE_STRN.f90` — 被转换单元：`USE GAP_EXT_EXPL_MOD, ONLY : STRAIN` +
  数组元素赋值 + `CALL PRIN_3D ( STRAIN, SUMV )` 整数组实参。
- `PRIN_3D.f90` — native callee，显式形状 dummy（`REAL(8) :: STR(9)`）。
- `DRIVER.f90` — native 入口，调用 `USE_STRN`，输出 `12.0` + 自检。
- `f2c_convert.txt` — `MOD.f90` + `USE_STRN.f90`（PRIN_3D/DRIVER 保持 native）。

## 来源

`benchmarks/MYSTRAN/Source/LK9/L92/SOLID_STRAIN_OUTPUTS.f90`（edd 循环
BUILD_FAIL，bisect_logs/057.log）：
`USE MODEL_STUF, ONLY : STRAIN, TYPE` + `CALL PRINCIPAL_3D ( STRAIN, ... )`，
MODEL_STUF.f03 保持 native，生成 `F2C_ABI_MODULE(model_stuf, strain).data()`
而 `SOLID_STRAIN_OUTPUTS.h` 声明 `extern f2c_r8 F2C_ABI_MODULE(model_stuf,
strain)[9];` → 编译错误。

## 验证

- Fortran（gfortran/ifort × i4/i8）：输出 `12.0` + `GAP_SELFCHECK_PASS`，exit 0。
- alforce：`USE_STRN.cpp` 生成 `.data()` 调用 → 混合构建编译失败（BUILD_FAIL）。
